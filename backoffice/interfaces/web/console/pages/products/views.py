"""商品列表與編輯。成本欄位只有 catalog.sku.view_cost 看得到、改得到；有庫存權限的人看得到可用庫存。"""

from django.db.models import Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.views import View

from backoffice.domain.catalog import selectors, services
from backoffice.domain.catalog.models import SKU, Category
from backoffice.domain.inventory import selectors as inventory
from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core.exceptions import DomainError, StaleVersion
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import (
    BatchActionView,
    Filter,
    HtmxListView,
    ModalFormView,
    toast,
    trigger,
)

from .forms import ProductCreateForm, SkuEditForm


def _in_categories(qs, codes):
    cond = Q()
    for code in codes:
        cond |= Q(product__category__path__contains=f"/{code}/")
    return qs.filter(cond)


class ProductListView(HtmxListView):
    required_perm = "catalog.sku.view"
    menu = MenuItem("庫存", "商品列表", icon="tag", order=10)
    template_name = "console/products/list.html"
    search_fields = ("code", "product__name", "barcode")
    sort_fields = {"code": "code", "name": "product__name", "price": "list_price"}
    default_sort = "code"
    changed_event = "products:changed"

    @property
    def filters(self):
        return (
            Filter(
                "category",
                "分類",
                [(c.code, ("　" if c.parent_id else "") + c.name) for c in Category.objects.all()],
                apply=_in_categories,
            ),
            Filter("status", "狀態", SKU.Status.choices),
        )

    def get_queryset(self):
        return selectors.skus()

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        ctx.update(can_view_cost=selectors.can_view_cost(user), can_edit=has_perm(user, "catalog.sku.edit"))
        if has_perm(user, "inventory.stock.view"):
            stock = inventory.sellable_by_sku(user, [s.pk for s in ctx["rows"]])
            for s in ctx["rows"]:
                s.available, s.low = stock.get(s.pk, (0, False))
            ctx["can_view_stock"] = True
        return ctx


class ProductCreateView(ModalFormView):
    required_perm = "catalog.sku.create"
    form_class = ProductCreateForm
    title = "新增商品"
    submit_label = "建立（先存成草稿）"
    changed_events = ("products:changed",)

    def get_form_kwargs(self):
        return {"can_view_cost": selectors.can_view_cost(self.request.user)}

    def form_valid(self, form):
        d = form.cleaned_data
        self.created = services.create_product(
            self.request.user,
            code=d["code"].strip().upper(),
            name=d["name"],
            category=d["category"],
            list_price=d["list_price"],
            cost=d.get("cost"),
        )

    def get_success_message(self):
        return f"已建立 {self.created.code}（草稿）"


class ProductEditView(RequiredPermMixin, View):
    required_perm = "catalog.sku.view"
    template_name = "console/products/edit.html"

    def get_sku(self, code):
        sku = selectors.skus().filter(code=code).first()
        if sku is None:
            raise Http404
        return sku

    def initial(self, sku):
        return {
            "name": sku.product.name,
            "category": sku.product.category,
            "list_price": sku.list_price,
            "cost": sku.cost,
            "status": sku.status,
            "barcode": sku.barcode,
        }

    def render_page(self, request, sku, form, status=200, form_version=None):
        return render(
            request,
            self.template_name,
            {
                "sku": sku,
                "form": form,
                "form_version": form_version,
                "can_edit": has_perm(request.user, "catalog.sku.edit"),
                "can_view_cost": selectors.can_view_cost(request.user),
                "siblings": sku.product.skus.all(),
                "stock_levels": inventory.levels_for_sku(request.user, sku)
                if has_perm(request.user, "inventory.stock.view")
                else None,
            },
            status=status,
        )

    def get(self, request, code):
        sku = self.get_sku(code)
        return self.render_page(
            request,
            sku,
            SkuEditForm(initial=self.initial(sku), can_view_cost=selectors.can_view_cost(request.user)),
        )

    def post(self, request, code):
        sku = self.get_sku(code)
        if not has_perm(request.user, "catalog.sku.edit"):
            from backoffice.foundation.accounts.exceptions import MissingPermission

            raise MissingPermission("catalog.sku.edit")
        form = SkuEditForm(request.POST, can_view_cost=selectors.can_view_cost(request.user))
        raw = request.POST.get("version", "")
        version = int(raw) if raw.isdigit() else None
        if form.is_valid():
            d = form.cleaned_data
            try:
                services.update_sku(
                    request.user,
                    sku,
                    name=d["name"],
                    category=d["category"],
                    list_price=d["list_price"],
                    cost=d.get("cost"),
                    status=d["status"],
                    barcode=d["barcode"],
                    expected_version=version,
                )
            except StaleVersion as exc:
                # 保留使用者打的內容和舊版本號：要先重新整理看到別人的修改，才能再存
                form.add_error(None, f"{exc}，請重新整理看過最新內容再改")
                return self.render_page(request, self.get_sku(code), form, status=422, form_version=version)
            except (DomainError, ValueError) as exc:
                form.add_error(None, str(exc))
            else:
                if request.headers.get("HX-Request"):
                    response = self.render_page(request, self.get_sku(code), form)
                    return trigger(response, {"toast": toast("已儲存")})
                return redirect("console:products:edit", code=code)
        return self.render_page(request, sku, form, status=422, form_version=version)


class ProductBatchView(BatchActionView):
    required_perm = "catalog.sku.edit"
    actions = {"activate": "上架", "deactivate": "下架"}
    changed_events = ("products:changed",)

    def get_queryset(self, ids):
        return selectors.skus().filter(pk__in=ids)

    def perform(self, action, objects):
        status = SKU.Status.ACTIVE if action == "activate" else SKU.Status.INACTIVE
        return services.set_status(self.request.user, objects, status)
