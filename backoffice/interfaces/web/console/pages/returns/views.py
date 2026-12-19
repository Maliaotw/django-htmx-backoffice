"""退換貨：核准之後的退換貨單一覽（待收貨、已驗收、待退款、退款待核准），客服和主管追進度用。

每一列就是一張工單；動作都在工單處理頁做，這裡只負責「現在卡在哪一步、等誰」。
"""

from django.db.models import Q

from backoffice.domain.aftersales import selectors
from backoffice.domain.aftersales.models import Ticket
from backoffice.foundation.accounts.permissions import scope_for
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import Filter, HtmxListView
from backoffice.platform.sysconfig.services import get as setting

S = Ticket.Status
SCOPE_LABELS = {"own_dept": "本部門", "dept_tree": "本部門與下層", "all": "全部"}
TABS = [
    ("active", "進行中", Q(status__in=[S.APPROVED, S.AWAITING_RECEIPT, S.INSPECTED, S.AWAITING_REFUND])),
    ("awaiting_receipt", "待收貨", Q(status=S.AWAITING_RECEIPT)),
    ("inspected", "已驗收待出貨", Q(status=S.INSPECTED)),
    (
        "awaiting_refund",
        "待退款",
        Q(status=S.AWAITING_REFUND, refund__isnull=True)
        | Q(status=S.AWAITING_REFUND, refund__status="rejected"),
    ),
    ("refund_approval", "退款待核准", Q(status=S.AWAITING_REFUND, refund__status="pending_approval")),
    ("closed", "已完成", Q(status=S.CLOSED) & ~Q(return_receipt_number="")),
]


class ReturnFlowListView(HtmxListView):
    required_perm = "aftersales.ticket.view"
    menu = MenuItem("售後", "退換貨進度", icon="truck", order=20)
    template_name = "console/returns/list.html"
    search_fields = ("number", "customer__name", "return_receipt_number", "order__number")
    sort_fields = {"number": "number", "updated_at": "updated_at"}
    default_sort = "-updated_at"
    changed_event = "tickets:changed"

    @property
    def filters(self):
        return (Filter("type", "類型", [(Ticket.Type.RETURN, "退貨"), (Ticket.Type.EXCHANGE, "換貨")]),)

    def tab(self) -> str:
        tab = self.request.GET.get("tab", "active")
        return tab if tab in {t[0] for t in TABS} else "active"

    def get_queryset(self):
        cond = next(c for key, _, c in TABS if key == self.tab())
        return (
            selectors.tickets_for(self.request.user)
            .filter(type__in=[Ticket.Type.RETURN, Ticket.Type.EXCHANGE])
            .filter(cond)
            .select_related("refund", "exchange_order", "assignee")
            .prefetch_related("lines__order_line")
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        base = selectors.tickets_for(self.request.user).filter(
            type__in=[Ticket.Type.RETURN, Ticket.Type.EXCHANGE]
        )
        scope = scope_for(self.request.user, "aftersales.ticket.view")
        ctx.update(
            tabs=[
                (key, label, base.filter(cond).count() if key != "closed" else None)
                for key, label, cond in TABS
            ],
            tab=self.tab(),
            threshold=int(setting("aftersales.approval_threshold")),
            scope_label=SCOPE_LABELS.get(scope, "") if scope != "all" else "",
        )
        return ctx
