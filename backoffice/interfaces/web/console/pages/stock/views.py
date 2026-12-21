"""庫存總覽與異動紀錄。一列是一個「SKU × 倉庫」；調整、安全庫存、調撥都是 Modal，成功後列表重抓。"""

from django.db.models import Exists, OuterRef, Q
from django.http import Http404

from backoffice.domain.catalog.models import Category
from backoffice.domain.inventory import selectors, services
from backoffice.domain.inventory.models import PurchaseOrder, PurchaseOrderLine, StockMovement
from backoffice.foundation.accounts.permissions import has_perm, scope_for
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import Filter, HtmxListView, ModalFormView

from .forms import AdjustForm, SafetyStockForm, TransferForm

SCOPE_LABELS = {"own_dept": "本部門的倉庫", "dept_tree": "本部門與下層的倉庫", "all": "全部倉庫"}


def scope_label(user, code="inventory.stock.view") -> str:
    label = SCOPE_LABELS.get(scope_for(user, code) or "", "")
    if user.department and scope_for(user, code) != "all":
        return f"{user.department.name}（{label}）"
    return label


def _in_categories(qs, codes):
    cond = Q()
    for code in codes:
        cond |= Q(sku__product__category__path__contains=f"/{code}/")
    return qs.filter(cond)


def _only_low(qs, _values):
    return qs.filter(selectors.low_condition())


def _only_transit(qs, _values):
    open_lines = PurchaseOrderLine.objects.filter(
        purchase_order__status__in=PurchaseOrder.OPEN,
        sku_id=OuterRef("sku_id"),
        purchase_order__warehouse_id=OuterRef("warehouse_id"),
    )
    return qs.filter(Exists(open_lines))


class StockListView(HtmxListView):
    required_perm = "inventory.stock.view"
    menu = MenuItem("庫存", "庫存總覽", icon="warehouse", order=20)
    template_name = "console/stock/list.html"
    search_fields = ("sku__code", "sku__product__name", "sku__barcode")
    sort_fields = {
        "sku": "sku__code",
        "available": "available_qty",
        "on_hand": "on_hand",
        "warehouse": "warehouse__sort_order",
    }
    default_sort = "sku,warehouse"
    changed_event = "stock:changed"
    paginate_by = 50

    @property
    def filters(self):
        return (
            Filter(
                "warehouse",
                "倉庫",
                [(w.code, w.name) for w in selectors.warehouses(self.request.user)],
                lookup="warehouse__code",
            ),
            Filter(
                "category",
                "分類",
                [(c.code, ("　" if c.parent_id else "") + c.name) for c in Category.objects.all()],
                apply=_in_categories,
            ),
            Filter("low", "只看低庫存", [("1", "只看低庫存")], apply=_only_low),
            Filter("transit", "只看有在途", [("1", "只看有在途")], apply=_only_transit),
        )

    def get_queryset(self):
        return selectors.levels(self.request.user)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        rows = list(ctx["rows"])
        transit = services.in_transit({r.sku_id for r in rows})
        for r in rows:
            r.in_transit = transit.get((r.sku_id, r.warehouse_id), 0)
        ctx.update(
            rows=rows,
            scope_label=scope_label(user),
            can_adjust=has_perm(user, "inventory.stock.adjust"),
            can_transfer=has_perm(user, "inventory.stock.transfer"),
            low_count=selectors.levels(user).filter(selectors.low_condition()).count(),
        )
        return ctx


class MovementListView(HtmxListView):
    """唯讀帳本：不能改也不能刪。"""

    required_perm = "inventory.stock.view"
    menu = MenuItem("庫存", "庫存異動紀錄", icon="log", order=25)
    template_name = "console/stock/movements.html"
    search_fields = ("sku__code", "sku__product__name", "source_ref", "note")
    sort_fields = {"created_at": "created_at", "quantity": "quantity"}
    default_sort = "-created_at"
    changed_event = "stock:changed"
    paginate_by = 50

    @property
    def filters(self):
        return (
            Filter(
                "warehouse",
                "倉庫",
                [(w.code, w.name) for w in selectors.warehouses(self.request.user)],
                lookup="warehouse__code",
            ),
            Filter("type", "類型", StockMovement.Type.choices),
        )

    def get_queryset(self):
        qs = selectors.movements(self.request.user)
        if sku := self.request.GET.get("sku", "").strip():
            qs = qs.filter(sku__code=sku)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["scope_label"] = scope_label(self.request.user)
        ctx["sku_filter"] = self.request.GET.get("sku", "").strip()
        user = self.request.user
        # 來源單據只在打得開時給連結，否則只顯示編號（權限決定看得到什麼）
        ctx["can_open"] = {
            source: has_perm(user, code)
            for source, code in (
                ("purchase_order", "inventory.po.view"),
                ("stock_count", "inventory.stocktake.view"),
                ("order", "orders.order.view"),
                ("ticket", "aftersales.ticket.view"),
            )
        }
        return ctx


class _LevelModal(ModalFormView):
    changed_events = ("stock:changed",)

    def get_object(self):
        level = selectors.levels(self.request.user).filter(pk=self.kwargs["pk"]).first()
        if level is None:
            raise Http404
        return level

    @property
    def title(self):
        return f"{self.object.sku.code} · {self.object.warehouse.name}"


class AdjustView(_LevelModal):
    required_perm = "inventory.stock.adjust"
    form_class = AdjustForm
    submit_label = "調整並寫入異動紀錄"

    @property
    def title(self):
        lv = self.object
        return f"調整庫存：{lv.sku.code} · {lv.warehouse.name}（在庫 {lv.on_hand}、已保留 {lv.reserved}）"

    def form_valid(self, form):
        self.movement = services.adjust(
            self.request.user,
            self.object,
            quantity=form.signed_quantity(),
            reason=form.cleaned_data["reason"],
            note=form.cleaned_data["note"],
        )

    def get_success_message(self):
        m = self.movement
        return f"已調整 {m.sku.code}：{m.quantity:+d}，在庫剩 {m.on_hand_after}；異動紀錄多 1 筆"


class SafetyStockView(_LevelModal):
    required_perm = "inventory.stock.adjust"
    form_class = SafetyStockForm

    @property
    def title(self):
        return f"安全庫存：{self.object.sku.code} · {self.object.warehouse.name}"

    def get_form(self, data=None):
        return SafetyStockForm(data=data, initial={"safety_stock": self.object.safety_stock})

    def form_valid(self, form):
        services.set_safety_stock(self.request.user, self.object, form.cleaned_data["safety_stock"])

    def get_success_message(self):
        return f"{self.object.sku.code} 的安全庫存已更新"


class TransferView(_LevelModal):
    required_perm = "inventory.stock.transfer"
    form_class = TransferForm
    submit_label = "調撥"

    @property
    def title(self):
        lv = self.object
        return f"調撥：{lv.sku.code} 從{lv.warehouse.name}轉出（可用 {lv.available}）"

    def targets(self):
        return selectors.warehouses(self.request.user, "inventory.stock.transfer").exclude(
            pk=self.object.warehouse_id
        )

    def get_form_kwargs(self):
        return {"targets": self.targets()}

    def form_valid(self, form):
        target = self.targets().get(code=form.cleaned_data["target"])
        self.ref = services.transfer(
            self.request.user,
            self.object.sku,
            self.object.warehouse,
            target,
            quantity=form.cleaned_data["quantity"],
            note=form.cleaned_data["note"],
        )

    def get_success_message(self):
        return f"已調撥（{self.ref}），異動紀錄多 2 筆"
