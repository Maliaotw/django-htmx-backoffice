"""工單的查詢。後台與 API 一律經過 scoped()，所以同一個人從畫面或 API 看到的筆數一樣。"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta

from django.db.models import Q, QuerySet
from django.utils import timezone

from backoffice.foundation.accounts.models import Department, User
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.accounts.scoping import scoped

from .models import AISuggestionReview, Ticket

VIEW = "aftersales.ticket.view"
DUE_SOON = timedelta(hours=2)


def _base() -> QuerySet[Ticket]:
    return Ticket.objects.select_related("customer", "assignee", "department", "order", "ai")


def tickets_for(user, code: str = VIEW) -> QuerySet[Ticket]:
    return scoped(user, _base(), code)


def get_for(user, pk, code: str = VIEW) -> Ticket:
    """不在範圍內一律當作不存在（404）。"""
    return tickets_for(user, code).get(pk=pk)


def due_condition(now=None) -> Q:
    now = now or timezone.now()
    soon = now + DUE_SOON
    return Q(status__in=Ticket.OPEN) & (
        Q(first_responded_at__isnull=True, first_response_due__lte=soon) | Q(resolve_due__lte=soon)
    )


def overdue_condition(now=None) -> Q:
    now = now or timezone.now()
    return Q(status__in=Ticket.OPEN) & (
        Q(first_responded_at__isnull=True, first_response_due__lt=now) | Q(resolve_due__lt=now)
    )


INBOX_TABS = {
    "mine": ("指派給我", lambda u: Q(assignee=u, status__in=Ticket.OPEN)),
    "unassigned": ("未指派", lambda u: Q(assignee__isnull=True, status__in=Ticket.OPEN)),
    "due": ("即將逾時", lambda u: due_condition()),
    "approval": ("待核准", lambda u: Q(approval_requested_at__isnull=False, status__in=Ticket.OPEN)),
    "all": ("全部", lambda u: Q()),
    "closed": (
        "已結案",
        lambda u: Q(status__in=[Ticket.Status.CLOSED, Ticket.Status.APPROVED, Ticket.Status.REJECTED]),
    ),
}


def inbox_tabs(user) -> list[str]:
    tabs = ["mine", "unassigned", "due"]
    if has_perm(user, "aftersales.ticket.approve"):
        tabs.append("approval")
    return [*tabs, "all", "closed"]


def tab_counts(user) -> dict[str, int]:
    qs = tickets_for(user)
    return {key: qs.filter(INBOX_TABS[key][1](user)).count() for key in inbox_tabs(user)}


def assignable_users(user, ticket: Ticket | None = None) -> list[User]:
    """可以被指派的人：有檢視工單權限、而且工單在他的範圍內的後台人員。"""
    candidates = User.objects.filter(kind=User.Kind.STAFF, is_active=True).select_related("department")
    result = []
    for person in candidates:
        if not has_perm(person, VIEW):
            continue
        if ticket is not None and not scoped(person, Ticket.objects.filter(pk=ticket.pk), VIEW).exists():
            continue
        result.append(person)
    return result


def suggestion_departments() -> dict[str, str]:
    return {d.code: d.name for d in Department.objects.filter(code__in=["cs-1", "cs-2"])}


def for_customer(customer) -> QuerySet[Ticket]:
    if customer is None:
        return Ticket.objects.none()
    return Ticket.objects.filter(customer=customer).select_related("order")


def public_timeline(ticket: Ticket):
    """前台看得到的：顧客與客服的公開訊息，加上狀態變更。"""
    return (
        ticket.messages.filter(visibility="public").select_related("author").prefetch_related("attachments")
    )


def timeline(ticket: Ticket) -> list:
    """後台時間軸：訊息、內部備註、系統事件混排。"""
    items = [
        ("message", m.created_at, m)
        for m in ticket.messages.select_related("author").prefetch_related("attachments")
    ]
    items += [("event", e.created_at, e) for e in ticket.events.select_related("actor")]
    return sorted(items, key=lambda x: (x[1], 0 if x[0] == "event" else 1))


FIELD_LABELS = {"type": "類型", "sub_reason": "子原因", "priority": "急迫度", "department": "負責部門"}
BUCKETS = [(0.0, 0.5), (0.5, 0.7), (0.7, 0.85), (0.85, 1.01)]


def ai_accuracy(user=None, *, days: int | None = None) -> dict:
    """AI 分類準確率：各欄位採納率、最常被改的組合、信心分數與正確率的關係。忽略的建議不算。"""
    qs = AISuggestionReview.objects.exclude(decision=AISuggestionReview.Decision.IGNORE)
    if user is not None:
        qs = qs.filter(ticket__in=tickets_for(user).values("pk"))
    if days:
        qs = qs.filter(created_at__gte=timezone.now() - timedelta(days=days))
    reviews = list(qs.values("suggested", "final", "confidence", "decision"))
    depts = {str(d.pk): d.name for d in Department.objects.all()}
    labels = {
        "type": dict(Ticket.Type.choices),
        "sub_reason": dict(Ticket.SubReason.choices),
        "priority": {str(k): v for k, v in Ticket.PRIORITY_LABELS.items()},
        "department": depts,
    }
    fields = []
    for field, label in FIELD_LABELS.items():
        same = 0
        corrected: Counter = Counter()
        for r in reviews:
            s, f = r["suggested"].get(field), r["final"].get(field)
            if str(s) == str(f):
                same += 1
            else:
                corrected[(str(s), str(f))] += 1
        fields.append(
            {
                "field": field,
                "label": label,
                "accept_rate": round(same / len(reviews), 3) if reviews else None,
                "most_corrected": [
                    {
                        "from": a,
                        "to": b,
                        "from_label": labels[field].get(a, a),
                        "to_label": labels[field].get(b, b),
                        "count": n,
                    }
                    for (a, b), n in corrected.most_common(5)
                ],
            }
        )
    buckets = []
    for lo, hi in BUCKETS:
        rows = [r for r in reviews if r["confidence"] is not None and lo <= r["confidence"] < hi]
        right = sum(
            1
            for r in rows
            if all(str(r["suggested"].get(f)) == str(r["final"].get(f)) for f in ("type", "sub_reason"))
        )
        buckets.append(
            {
                "min": lo,
                "max": min(hi, 1.0),
                "count": len(rows),
                "accuracy": round(right / len(rows), 3) if rows else None,
            }
        )
    all_right = sum(1 for r in reviews if r["decision"] == AISuggestionReview.Decision.ACCEPT)
    return {
        "reviewed_count": len(reviews),
        "fully_accepted_rate": round(all_right / len(reviews), 3) if reviews else None,
        "fields": fields,
        "confidence_buckets": buckets,
    }
