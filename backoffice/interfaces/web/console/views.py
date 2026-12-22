import json
from datetime import timedelta

from django.db.models import Avg, Count, F, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from django.views.generic import TemplateView

from backoffice.domain.aftersales import selectors as tickets
from backoffice.domain.aftersales.models import Ticket
from backoffice.domain.orders.models import Order
from backoffice.foundation.accounts.access import LOGIN, RequiredPermMixin
from backoffice.foundation.accounts.permissions import effective_codes, has_perm
from backoffice.foundation.core.registry import MenuItem
from backoffice.platform.notifications.services import unread_count
from backoffice.platform.tasks.models import TaskRun

PAID = [Order.Status.PAID, Order.Status.PICKING, Order.Status.SHIPPED, Order.Status.COMPLETED]
RANGES = {"1": ("今天", 1), "7": ("7 天", 7), "30": ("30 天", 30)}


def _greeting() -> str:
    hour = timezone.localtime().hour
    return "早安" if hour < 11 else "午安" if hour < 18 else "晚安"


def _pct_change(now, before):
    if not before:
        return None
    return round((now - before) / before * 100, 1)


class DashboardView(RequiredPermMixin, TemplateView):
    """儀表板：卡片依權限出現，沒權限的卡片不渲染。每個角色一登入就知道今天先做什麼。"""

    required_perm = LOGIN
    menu = MenuItem("首頁", "儀表板", icon="home", order=0)
    template_name = "console/dashboard.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        key = self.request.GET.get("range", "7")
        label, days = RANGES.get(key, RANGES["7"])
        now = timezone.now()
        start, prev_start = now - timedelta(days=days), now - timedelta(days=days * 2)
        mine = TaskRun.objects.filter(owner=user)
        ctx.update(
            greeting=_greeting(),
            range_key=key if key in RANGES else "7",
            range_label=label,
            ranges=[(k, v[0]) for k, v in RANGES.items()],
            running=mine.filter(status__in=TaskRun.ACTIVE).count(),
            unread=unread_count(user),
            perm_count=len(effective_codes(user)),
            recent_runs=mine[:5],
        )
        if has_perm(user, "aftersales.ticket.view"):
            qs = tickets.tickets_for(user)
            ctx["ticket_cards"] = {
                "mine": qs.filter(assignee=user, status__in=Ticket.OPEN).count(),
                "unassigned": qs.filter(assignee__isnull=True, status__in=Ticket.OPEN).count(),
                "due": qs.filter(tickets.due_condition(now)).count(),
                "overdue": qs.filter(tickets.overdue_condition(now)).count(),
            }
            # 「即將逾時」的條件本來就含已逾時；儀表板提示只算還沒逾時、2 小時內到期的
            cards = ctx["ticket_cards"]
            cards["due_soon"] = max(0, cards["due"] - cards["overdue"])
            ctx["my_tickets"] = qs.filter(assignee=user, status__in=Ticket.OPEN).order_by("resolve_due")[:5]
            if has_perm(user, "aftersales.ticket.approve"):
                waiting = qs.filter(
                    approval_requested_at__isnull=False,
                    status__in=[*Ticket.OPEN, Ticket.Status.AWAITING_REFUND],
                )
                ctx["approvals"] = waiting.select_related("refund")[:5]
                ctx["approval_count"] = (ctx.get("approval_count") or 0) + waiting.count()
            by_type = qs.filter(created_at__gte=start).values("type").annotate(n=Count("pk")).order_by("-n")
            labels = dict(Ticket.Type.choices)
            ctx["type_chart"] = {
                "xAxis": {"type": "category", "data": [labels[r["type"]] for r in by_type]},
                "yAxis": {"type": "value"},
                "tooltip": {},
                "series": [{"type": "bar", "data": [r["n"] for r in by_type], "name": "工單數"}],
            }
            ctx["type_chart_json"] = json.dumps(ctx["type_chart"], ensure_ascii=False)
            ctx["type_rows"] = [(labels[r["type"]], r["n"]) for r in by_type]
            responded = qs.filter(created_at__gte=start, first_responded_at__isnull=False).aggregate(
                avg=Avg(F("first_responded_at") - F("created_at"))
            )["avg"]
            ctx["avg_first_response"] = round(responded.total_seconds() / 3600, 1) if responded else None
        if has_perm(user, "inventory.stock.view"):
            from backoffice.domain.inventory import selectors as inventory
            from backoffice.domain.inventory.models import PurchaseOrder, StockCount

            today = timezone.localdate()
            pos = inventory.purchase_orders(user).filter(status__in=PurchaseOrder.OPEN)
            ctx["stock_cards"] = {
                "low": inventory.levels(user).filter(inventory.low_condition()).count(),
                "to_receive": pos.count() if has_perm(user, "inventory.po.view") else None,
                "late": pos.filter(expected_at__lt=today).count()
                if has_perm(user, "inventory.po.view")
                else 0,
                "review": inventory.stock_counts(user).filter(status=StockCount.Status.REVIEW).count()
                if has_perm(user, "inventory.stocktake.view")
                else None,
                "returns": inventory.return_receipts(user).filter(status="awaiting").count()
                if has_perm(user, "inventory.return.inspect")
                else None,
            }
            ctx["low_levels"] = (
                inventory.levels(user).filter(inventory.low_condition()).order_by("available_qty")[:5]
            )
        if has_perm(user, "pricing.rule.approve"):
            from backoffice.domain.pricing import selectors as pricing

            pending_rules = pricing.rules().filter(status="pending_approval").exclude(created_by=user)
            ctx["rule_approvals"] = pending_rules.order_by("created_at")[:5]
            ctx["approval_count"] = (ctx.get("approval_count") or 0) + pending_rules.count()
        if has_perm(user, "customers.segment.view"):
            from backoffice.domain.customers import selectors as customers
            from backoffice.domain.customers.models import Customer

            cards = {c["segment"].key: c for c in customers.segment_overview()}
            ctx["segment_cards"] = [cards[k] for k in ("champions", "loyal", "at_risk", "new") if k in cards]
            # 即將流失的高價值客戶：在「需喚回」裡消費分數最高的
            ctx["at_risk_top"] = list(
                Customer.objects.filter(segment="at_risk").order_by("-m_score", "r_score", "number")[:5]
            )
        if has_perm(user, "ai.report.view"):
            acc = tickets.ai_accuracy(user, days=days if days > 1 else 7)
            ctx["ai_rate"] = acc["fully_accepted_rate"]
            ctx["ai_reviewed"] = acc["reviewed_count"]
        if has_perm(user, "orders.order.view"):
            orders = Order.objects.filter(status__in=PAID, kind=Order.Kind.SALE)  # 換貨出貨單金額 0，不算營收
            cur = orders.filter(placed_at__gte=start).aggregate(total=Sum("total"), n=Count("pk"))
            prev = orders.filter(placed_at__gte=prev_start, placed_at__lt=start).aggregate(
                total=Sum("total"), n=Count("pk")
            )
            returns = Ticket.objects.filter(created_at__gte=start, type__in=["return", "exchange"]).count()
            ctx["sales"] = {
                "revenue": cur["total"] or 0,
                "revenue_change": _pct_change(float(cur["total"] or 0), float(prev["total"] or 0)),
                "orders": cur["n"],
                "orders_change": _pct_change(cur["n"], prev["n"]),
                "return_rate": round(returns / cur["n"] * 100, 1) if cur["n"] else None,
                "aov": (cur["total"] / cur["n"]) if cur["n"] else None,
            }
            trend_days = max(days, 7)
            daily = (
                orders.filter(placed_at__gte=now - timedelta(days=trend_days))
                .annotate(day=TruncDate("placed_at"))
                .values("day")
                .annotate(total=Sum("total"))
                .order_by("day")
            )
            rows = [(r["day"].strftime("%m/%d"), float(r["total"])) for r in daily]
            ctx["trend_rows"] = rows
            ctx["trend_chart"] = {
                "xAxis": {"type": "category", "data": [d for d, _ in rows]},
                "yAxis": {"type": "value"},
                "tooltip": {"trigger": "axis"},
                "series": [
                    {
                        "type": "line",
                        "areaStyle": {"opacity": 0.12},
                        "data": [v for _, v in rows],
                        "name": "營收",
                    }
                ],
            }
            ctx["trend_chart_json"] = json.dumps(ctx["trend_chart"], ensure_ascii=False)
        return ctx
