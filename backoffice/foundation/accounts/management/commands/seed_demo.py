"""示範資料（第 0 期只有組織、角色和示範帳號；商品、訂單、工單在第 1 期加入）。

固定內容、可重複執行：已存在就更新，不會重複建立。
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from backoffice.foundation.accounts.models import Department, Permission, Role, User
from backoffice.foundation.accounts.services.registry_sync import sync_permissions

DEPARTMENTS = [
    ("hq", "總經理室", None),
    ("cs", "客服部", "hq"),
    ("cs-1", "客服一組", "cs"),
    ("cs-2", "客服二組", "cs"),
    ("sales", "業務部", "hq"),
    ("ops", "營運部", "hq"),
    ("logistics", "物流部", "hq"),
    ("wh-north", "北倉", "logistics"),
    ("wh-south", "南倉", "logistics"),
    ("purchasing", "採購部", "hq"),
]

# (key, 名稱, 身分, 範圍, 權限碼)。第 1 期起各業務 app 的碼會再加進來。
ROLES = [
    ("customer", "顧客", "portal", "own_dept", []),
    ("agent", "客服專員", "console", "own_dept", []),
    ("cs-lead", "客服主管", "console", "dept_tree", ["tasks.run.manage", "accounts.user.view"]),
    ("warehouse", "倉管", "console", "own_dept", []),
    ("sales", "業務", "console", "own_dept", []),
    (
        "manager",
        "店長",
        "console",
        "all",
        ["tasks.run.manage", "accounts.user.view", "accounts.user.edit", "sysconfig.setting.view"],
    ),
    ("purchaser", "採購", "console", "own_dept", []),
]

# (email, 姓名, 身分, 部門, 角色)
ACCOUNTS = [
    ("customer@demo.test", "林小晴", User.Kind.CUSTOMER, None, ["customer"]),
    ("agent@demo.test", "陳客服", User.Kind.STAFF, "cs-1", ["agent"]),
    ("agent2@demo.test", "張客服", User.Kind.STAFF, "cs-2", ["agent"]),
    ("cs-lead@demo.test", "王主管", User.Kind.STAFF, "cs", ["cs-lead"]),
    ("warehouse@demo.test", "李倉管", User.Kind.STAFF, "wh-north", ["warehouse"]),
    ("sales@demo.test", "吳業務", User.Kind.STAFF, "sales", ["sales"]),
    ("manager@demo.test", "周店長", User.Kind.STAFF, "hq", ["manager"]),
    ("purchaser@demo.test", "鄭採購", User.Kind.STAFF, "purchasing", ["purchaser"]),
    ("superadmin@demo.test", "系統管理者", User.Kind.SUPERADMIN, None, []),
]


class Command(BaseCommand):
    help = "建立示範組織、角色與帳號（每個角色一個帳號）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--password", default="demo-password-2026", help="示範帳號的密碼（示範站用一鍵登入，不需要記）"
        )

    @transaction.atomic
    def handle(self, *args, **opts):
        if getattr(settings, "ENVIRONMENT", "dev") == "prod":
            raise CommandError("正式環境不能建立示範帳號")
        sync_permissions()
        depts = {}
        for i, (code, name, parent) in enumerate(DEPARTMENTS):
            dept, _ = Department.objects.update_or_create(
                code=code, defaults={"name": name, "parent": depts.get(parent), "sort_order": i}
            )
            depts[code] = dept
        roles = {}
        for key, name, identity, scope, codes in ROLES:
            role, _ = Role.objects.update_or_create(
                key=key, defaults={"name": name, "identity": identity, "scope": scope}
            )
            role.permissions.set(Permission.objects.filter(code__in=codes))
            roles[key] = role
        for email, name, kind, dept, role_keys in ACCOUNTS:
            user = User.objects.filter(email=email).first()
            if user is None:
                user = User.objects.create_user(email=email, password=opts["password"], name=name, kind=kind)
            user.name, user.kind, user.department = name, kind, depts.get(dept)
            user.save()
            user.roles.set([roles[k] for k in role_keys])
        Department.objects.filter(code="cs").update(manager=User.objects.get(email="cs-lead@demo.test"))
        Department.objects.filter(code="hq").update(manager=User.objects.get(email="manager@demo.test"))
        self.stdout.write(
            self.style.SUCCESS(
                f"示範資料完成：{len(DEPARTMENTS)} 個部門、{len(ROLES)} 個角色、{len(ACCOUNTS)} 個帳號"
            )
        )
