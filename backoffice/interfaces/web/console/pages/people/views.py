"""部門、人員與角色：第 0 期的完整範例頁（列表與片段、篩選排序分頁、Modal 表單、批次、權限與範圍）。

其他列表頁照這個寫：view 只呼叫 selectors／services，不自己判斷權限或範圍。
"""

from django.db.models import Count
from django.shortcuts import get_object_or_404
from django.views.generic import TemplateView

from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.accounts.models import Department, Role, User
from backoffice.foundation.accounts.permissions import has_perm, scope_for
from backoffice.foundation.accounts.scoping import scoped
from backoffice.foundation.accounts.services import users as user_services
from backoffice.foundation.core import catalog
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import (
    BatchActionView,
    Filter,
    HtmxListView,
    ModalFormView,
)

from .forms import StaffForm

SCOPE_LABELS = {"own_dept": "本部門", "dept_tree": "本部門與下層", "all": "全部"}


def _staff(user):
    return scoped(user, User.objects.filter(kind=User.Kind.STAFF), "accounts.user.view")


class PeopleListView(HtmxListView):
    required_perm = "accounts.user.view"
    menu = MenuItem("設定", "部門、人員與角色", icon="users", order=20)
    template_name = "console/people/list.html"
    search_fields = ("name", "email")
    sort_fields = {
        "name": "name",
        "email": "email",
        "department": "department__path",
        "last_login": "last_login",
    }
    default_sort = "name"
    changed_event = "people:changed"

    @property
    def filters(self):
        return (
            Filter(
                "department", "部門", [(str(d.pk), "　" * d.depth + d.name) for d in Department.objects.all()]
            ),
            Filter(
                "active",
                "狀態",
                [("1", "啟用中"), ("0", "已停用")],
                lookup="is_active",
                coerce=lambda v: v == "1",
            ),
        )

    def get_queryset(self):
        return _staff(self.request.user).select_related("department").prefetch_related("roles")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        ctx["scope_label"] = SCOPE_LABELS.get(scope_for(user, "accounts.user.view"), "")
        if user.department and ctx["scope_label"] != "全部":
            ctx["scope_label"] = f"{user.department.name}（{ctx['scope_label']}）"
        ctx["can_edit"] = has_perm(user, "accounts.user.edit")
        ctx["tab"] = "people"
        return ctx


class StaffCreateView(ModalFormView):
    required_perm = "accounts.user.edit"
    form_class = StaffForm
    title = "邀請人員"
    submit_label = "建立"
    changed_events = ("people:changed",)

    def form_valid(self, form):
        d = form.cleaned_data
        self.created = user_services.create_staff(
            self.request.user,
            email=d["email"],
            name=d["name"],
            department=d["department"],
            roles=d["roles"],
        )

    def get_success_message(self):
        return f"已建立 {self.created.name}"


class StaffEditView(ModalFormView):
    required_perm = "accounts.user.edit"
    form_class = StaffForm
    title = "編輯人員"
    changed_events = ("people:changed",)

    def get_object(self):
        return get_object_or_404(_staff(self.request.user), pk=self.kwargs["pk"])

    def get_form_kwargs(self):
        return {"instance": self.object}

    def form_valid(self, form):
        d = form.cleaned_data
        user_services.update_staff(
            self.request.user,
            self.object,
            name=d["name"],
            email=d["email"],
            department=d["department"],
            roles=d["roles"],
        )

    def get_success_message(self):
        return f"已更新 {self.object.name}"


class PeopleBatchView(BatchActionView):
    required_perm = "accounts.user.edit"
    actions = {"deactivate": "停用", "activate": "啟用"}
    changed_events = ("people:changed",)

    def get_queryset(self, ids):
        return _staff(self.request.user).filter(pk__in=ids)

    def perform(self, action, objects):
        return user_services.set_active(self.request.user, objects, action == "activate")


class DepartmentsView(RequiredPermMixin, TemplateView):
    required_perm = "accounts.user.view"
    template_name = "console/people/departments.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["departments"] = Department.objects.annotate(member_count=Count("members")).select_related(
            "manager"
        )
        ctx["tab"] = "departments"
        return ctx


class RolesView(RequiredPermMixin, TemplateView):
    """唯讀顯示每個角色有哪些權限碼；角色本身加減碼在超級管理員的權限矩陣頁做。"""

    required_perm = "accounts.user.view"
    template_name = "console/people/roles.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        roles = list(
            Role.objects.filter(identity="console")
            .prefetch_related("permissions")
            .annotate(user_count=Count("users"))
        )
        # 每個角色的碼依左側選單分組（和「我的權限」、權限矩陣同一份對應）
        for role in roles:
            role.sections = catalog.group_by_menu(
                [(p, "") for p in role.permissions.all()], code=lambda row: row[0].code
            )
        ctx["roles"] = roles
        ctx["tab"] = "roles"
        return ctx
