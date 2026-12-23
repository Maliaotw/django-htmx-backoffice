"""htmx 互動模式的共用零件：列表與片段同一支 view、OOB 分頁、共用 Modal 表單、HX-Trigger、批次動作。"""

from __future__ import annotations

import json
from typing import Any

from django.core.paginator import Paginator
from django.db.models import Q, QuerySet
from django.http import HttpResponse
from django.shortcuts import render
from django.utils.cache import patch_vary_headers
from django.views import View
from django.views.generic import TemplateView

from backoffice.foundation.accounts.access import RequiredPermMixin


def is_htmx(request) -> bool:
    return request.headers.get("HX-Request") == "true"


def toast(message: str, level: str = "success", **extra) -> dict:
    return {"message": message, "level": level, **extra}


def trigger(response: HttpResponse, events: dict[str, Any]) -> HttpResponse:
    """HX-Trigger 標頭：前端據此跳 Toast、刷新列表或更新徽章數字。"""
    existing = json.loads(response.get("HX-Trigger", "{}") or "{}")
    existing.update(events)
    # 標頭只能放 ASCII：中文用 \uXXXX 跳脫，瀏覽器的 JSON.parse 會還原
    response["HX-Trigger"] = json.dumps(existing, ensure_ascii=True)
    return response


def no_content() -> HttpResponse:
    """htmx 用的「沒有內容」：回 200 加 HX-Reswap: none，不換畫面，只處理標頭（HX-Trigger、HX-Redirect）。

    不用 204：示範站（Render）前面的代理對 204 回 5xx，瀏覽器收到的是錯誤，Django 這邊卻沒有任何錯誤紀錄。
    """
    response = HttpResponse(status=200)
    response["HX-Reswap"] = "none"
    return response


def done(message: str, *changed: str, level: str = "success") -> HttpResponse:
    """成功：不換畫面，讓 Modal 關閉、列表重抓、跳 Toast。"""
    events: dict[str, Any] = {"toast": toast(message, level), "modal:close": {}}
    for name in changed:
        events[name] = {}
    return trigger(no_content(), events)


class Filter:
    """篩選下拉。lookup 是欄位查詢；需要特別條件（例如分類含子分類）時給 apply(qs, values)。"""

    def __init__(self, name: str, label: str, choices, lookup: str | None = None, coerce=None, apply=None):
        self.name, self.label, self.choices = name, label, list(choices)
        self.lookup = lookup or name
        self.coerce = coerce or (lambda v: v)
        self.apply = apply


class HtmxListView(RequiredPermMixin, TemplateView):
    """一般請求回整頁；HX-Request 時只回 template 裡的 table partial（加 OOB 分頁列）。

    子類別給 template_name、get_queryset()、search_fields、filters、sort_fields。
    篩選、排序、搜尋、頁碼全部在網址參數，可收藏、可分享，上一頁可回復。
    """

    partial = "table"
    paginate_by = 20
    page_sizes = (20, 50, 100)
    search_fields: tuple[str, ...] = ()
    filters: tuple[Filter, ...] = ()
    sort_fields: dict[str, str] = {}
    default_sort = ""
    changed_event = "list:changed"
    scope_label = ""

    def get_queryset(self) -> QuerySet:
        raise NotImplementedError

    def filtered(self) -> QuerySet:
        qs = self.get_queryset()
        q = self.request.GET.get("q", "").strip()
        if q and self.search_fields:
            cond = Q()
            for f in self.search_fields:
                cond |= Q(**{f"{f}__icontains": q})
            extra = self.search_extra(q)
            if extra is not None:
                cond |= extra
            qs = qs.filter(cond)
        for flt in self.filters:
            values = [v for v in self.request.GET.getlist(flt.name) if v != ""]
            allowed = {str(c[0]) for c in flt.choices}
            values = [v for v in values if v in allowed]
            if values and flt.apply is not None:
                qs = flt.apply(qs, [flt.coerce(v) for v in values])
            elif values:
                qs = qs.filter(**{f"{flt.lookup}__in": [flt.coerce(v) for v in values]})
        return qs.order_by(*self.ordering())

    def search_extra(self, q: str) -> Q | None:
        """額外的搜尋條件（和 search_fields 用 OR 合併），例如加密欄位改查雜湊。"""
        return None

    def ordering(self) -> list[str]:
        sort = self.request.GET.get("sort", self.default_sort)
        result = []
        for part in [s for s in sort.split(",") if s]:
            key = part.lstrip("-")
            if key in self.sort_fields:  # 只接受白名單欄位
                result.append(("-" if part.startswith("-") else "") + self.sort_fields[key])
        return result or ["pk"]

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        qs = self.filtered()
        try:
            size = int(self.request.GET.get("size", self.paginate_by))
        except ValueError:
            size = self.paginate_by
        size = size if size in self.page_sizes else self.paginate_by
        page = Paginator(qs, size).get_page(self.request.GET.get("page"))
        params = self.request.GET.copy()
        params.pop("page", None)
        active_filters = [
            (f, [c for c in f.choices if str(c[0]) in self.request.GET.getlist(f.name)]) for f in self.filters
        ]
        ctx.update(
            page_obj=page,
            rows=page.object_list,
            q=self.request.GET.get("q", ""),
            sort=self.request.GET.get("sort", self.default_sort),
            size=size,
            page_sizes=self.page_sizes,
            filters=self.filters,
            active_filters=[(f, cs) for f, cs in active_filters if cs],
            selected={f.name: self.request.GET.getlist(f.name) for f in self.filters},
            base_query=params.urlencode(),
            list_url=self.request.path,
            changed_event=self.changed_event,
            scope_label=self.scope_label,
            is_htmx=is_htmx(self.request),
        )
        return ctx

    def render_to_response(self, context, **kwargs):
        response = super().render_to_response(context, **kwargs)
        # 同一個網址回整頁或片段，快取要分開
        patch_vary_headers(response, ("HX-Request", "HX-Target"))
        return response

    def get_template_names(self):
        names = super().get_template_names()
        target = self.request.headers.get("HX-Target", "")
        if is_htmx(self.request) and target == "list-region":
            return [f"{n}#{self.partial}" for n in names]
        return names


class ModalFormView(RequiredPermMixin, View):
    """新增和編輯共用的 Modal 表單。驗證失敗回 422 並重繪表單；成功回 204 加 HX-Trigger。"""

    form_class = None
    template_name = "shared/modal_form.html"
    title = ""
    submit_label = "儲存"
    success_message = "已儲存"
    changed_events: tuple[str, ...] = ("list:changed",)

    def get_object(self):
        return None

    def get_form_kwargs(self) -> dict:
        return {}

    def get_form(self, data=None):
        return self.form_class(data=data, **self.get_form_kwargs())

    def render_form(self, form, status=200):
        return render(
            self.request,
            self.template_name,
            {
                "form": form,
                "title": self.title,
                "submit_label": self.submit_label,
                "action": self.request.get_full_path(),
                "object": self.object,
            },
            status=status,
        )

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        return self.render_form(self.get_form())

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        form = self.get_form(request.POST)
        if form.is_valid():
            try:
                self.form_valid(form)
            except ValueError as exc:
                form.add_error(None, str(exc))
            else:
                return done(self.get_success_message(), *self.changed_events)
        return self.render_form(form, status=422)

    def form_valid(self, form):
        raise NotImplementedError

    def get_success_message(self) -> str:
        return self.success_message


class BatchActionView(RequiredPermMixin, View):
    """勾選列後送出；回結果摘要（成功幾筆、失敗原因）。"""

    actions: dict[str, str] = {}  # action key -> 顯示名稱
    changed_events: tuple[str, ...] = ("list:changed",)

    def get_queryset(self, ids):
        raise NotImplementedError

    def perform(self, action: str, objects) -> dict:
        raise NotImplementedError

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action", "")
        # 同一頁可能有兩份勾選框（手機卡片＋桌機表格），送出時去掉重複
        ids = list(dict.fromkeys(request.POST.getlist("ids")))
        if action not in self.actions or not ids:
            return trigger(no_content(), {"toast": toast("請先勾選資料並選擇動作", "warning")})
        result = self.perform(action, list(self.get_queryset(ids)))
        failed = result.get("failed", [])
        label = self.actions[action]
        msg = f"{label}：成功 {result['ok']} 筆"
        if failed:
            msg += f"，失敗 {len(failed)} 筆（" + "；".join(f"{n}：{r}" for n, r in failed[:3]) + "）"
        events = {"toast": toast(msg, "warning" if failed else "success"), "batch:clear": {}}
        for name in self.changed_events:
            events[name] = {}
        return trigger(no_content(), events)


def querystring(base: str, **updates) -> str:
    from django.http import QueryDict

    params = QueryDict(base, mutable=True)
    for k, v in updates.items():
        if v in (None, ""):
            params.pop(k, None)
        else:
            params[k] = v
    encoded = params.urlencode()
    return f"?{encoded}" if encoded else "?"


__all__ = [
    "BatchActionView",
    "Filter",
    "HtmxListView",
    "ModalFormView",
    "done",
    "is_htmx",
    "querystring",
    "toast",
    "trigger",
]
