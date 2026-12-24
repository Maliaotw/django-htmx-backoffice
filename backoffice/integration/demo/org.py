"""示範組織、角色與帳號（每個角色一個帳號）。重灌時也用這份把角色的權限碼還原。"""

from backoffice.foundation.accounts.models import Department, Permission, Role, User
from backoffice.foundation.accounts.permissions import invalidate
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

CATALOG_VIEW = ["catalog.category.view", "catalog.sku.view"]
STOCK_WORK = [
    "inventory.stock.view",
    "inventory.stock.adjust",
    "inventory.stock.transfer",
    "inventory.po.view",
    "inventory.po.receive",
    "inventory.return.inspect",
    "inventory.stocktake.view",
    "inventory.stocktake.edit",
]
TICKET_WORK = [
    "aftersales.ticket.view",
    "aftersales.ticket.create",
    "aftersales.ticket.edit",
    "aftersales.ticket.assign",
    "aftersales.ticket.reply",
    "aftersales.ticket.close",
    "ai.reply_draft.run",
]

# (key, 名稱, 身分, 範圍, 說明, 權限碼)
ROLES = [
    ("customer", "顧客", "portal", "own_dept", "前台顧客", ["portal.order.view", "portal.ticket.create"]),
    (
        "agent",
        "客服專員",
        "console",
        "own_dept",
        "處理本組的工單、驗收後退款（超過門檻送主管）、代客下單",
        [
            *TICKET_WORK,
            "orders.order.view",
            "orders.refund.create",
            "orders.order.create",
            "pricing.quote.run",
            "customers.customer.view",
            *CATALOG_VIEW,
            "customers.interaction.view",
            "customers.interaction.create",
        ],
    ),
    (
        "cs-lead",
        "客服主管",
        "console",
        "dept_tree",
        "分派、核准退換貨與大額退款、看 AI 準確率",
        [
            *TICKET_WORK,
            "aftersales.ticket.approve",
            "orders.order.view",
            "orders.refund.create",
            "customers.customer.view",
            "customers.pii.view",
            *CATALOG_VIEW,
            "ai.classify.run",
            "ai.report.view",
            "tasks.run.manage",
            "accounts.user.view",
            "dataio.report.view",
            "ai.report_query.run",
            "dataio.export.run",
            "customers.segment.view",
            "customers.interaction.view",
            "customers.interaction.create",
        ],
    ),
    (
        "warehouse",
        "倉管",
        "console",
        "own_dept",
        "本倉的庫存、收貨入庫、退貨驗收、出貨、調撥、盤點、庫存報表、批次設定安全庫存",
        [
            *CATALOG_VIEW,
            "orders.order.view",
            "orders.order.ship",
            *STOCK_WORK,
            "dataio.report.view",
            "ai.report_query.run",
            "dataio.export.run",
            "dataio.import.run",
        ],
    ),
    (
        "sales",
        "業務",
        "console",
        "own_dept",
        "客戶與訂單、建立客戶專屬價（大折扣送營運主管核准）、代客下單",
        [
            "customers.customer.view",
            "customers.pii.view",
            "orders.order.view",
            "orders.order.create",
            "pricing.rule.view",
            "pricing.rule.edit",
            "pricing.quote.run",
            *CATALOG_VIEW,
            "dataio.report.view",
            "ai.report_query.run",
            "customers.segment.view",
            "customers.interaction.view",
            "customers.interaction.create",
            "customers.segment.recompute",
            "customers.tier.recompute",
            "dataio.export.run",
        ],
    ),
    (
        "manager",
        "店長",
        "console",
        "all",
        "看全部報表與人員、核准盤點、批次調整售價",
        [
            "aftersales.ticket.view",
            "aftersales.ticket.approve",
            "aftersales.ticket.assign",
            "orders.order.view",
            "customers.customer.view",
            "customers.pii.view",
            *CATALOG_VIEW,
            "catalog.sku.create",
            "catalog.sku.edit",
            "catalog.sku.view_cost",
            "ai.report.view",
            "ai.classify.run",
            "tasks.run.manage",
            "accounts.user.view",
            "accounts.user.edit",
            "sysconfig.setting.view",
            "inventory.stock.view",
            "inventory.po.view",
            "inventory.stocktake.view",
            "inventory.stocktake.approve",
            "pricing.rule.view",
            "pricing.rule.approve",
            "pricing.quote.run",
            "dataio.report.view",
            "ai.report_query.run",
            "dataio.export.run",
            "dataio.import.run",
            "customers.segment.view",
            "customers.segment.recompute",
            "customers.tier.recompute",
            "customers.interaction.view",
        ],
    ),
    (
        "ops-lead",
        "營運主管",
        "console",
        "all",
        "核准超過門檻的折扣、看價格規則與毛利",
        [
            "pricing.rule.view",
            "pricing.rule.edit",
            "pricing.rule.approve",
            "pricing.quote.run",
            "orders.order.view",
            "customers.customer.view",
            *CATALOG_VIEW,
            "catalog.sku.view_cost",
            "inventory.stock.view",
            "sysconfig.setting.view",
            "dataio.report.view",
            "ai.report_query.run",
            "dataio.export.run",
            "customers.segment.view",
        ],
    ),
    (
        "purchaser",
        "採購",
        "console",
        "all",
        "商品主檔與成本、進貨單、各倉庫存、批次調整售價",
        [
            *CATALOG_VIEW,
            "catalog.sku.create",
            "catalog.sku.edit",
            "catalog.sku.view_cost",
            "inventory.stock.view",
            "inventory.po.view",
            "inventory.po.edit",
            "dataio.report.view",
            "ai.report_query.run",
            "dataio.export.run",
            "dataio.import.run",
        ],
    ),
]

# (email, 姓名, 身分, 部門, 角色)
ACCOUNTS = [
    ("customer@demo.test", "林小晴", User.Kind.CUSTOMER, None, ["customer"]),
    ("agent@demo.test", "陳客服", User.Kind.STAFF, "cs-1", ["agent"]),
    ("agent2@demo.test", "張客服", User.Kind.STAFF, "cs-2", ["agent"]),
    ("agent3@demo.test", "黃客服", User.Kind.STAFF, "cs-1", ["agent"]),
    ("cs-lead@demo.test", "王主管", User.Kind.STAFF, "cs", ["cs-lead"]),
    ("warehouse@demo.test", "李倉管", User.Kind.STAFF, "wh-north", ["warehouse"]),
    ("sales@demo.test", "吳業務", User.Kind.STAFF, "sales", ["sales"]),
    ("manager@demo.test", "周店長", User.Kind.STAFF, "hq", ["manager"]),
    ("ops@demo.test", "許營運", User.Kind.STAFF, "ops", ["ops-lead"]),
    ("purchaser@demo.test", "鄭採購", User.Kind.STAFF, "purchasing", ["purchaser"]),
    ("superadmin@demo.test", "系統管理者", User.Kind.SUPERADMIN, None, []),
]
DEMO_EMAILS = {a[0] for a in ACCOUNTS}


def seed_org(password: str) -> dict:
    sync_permissions()
    depts = {}
    for i, (code, name, parent) in enumerate(DEPARTMENTS):
        dept, _ = Department.objects.update_or_create(
            code=code, defaults={"name": name, "parent": depts.get(parent), "sort_order": i}
        )
        depts[code] = dept
    roles = {}
    for key, name, identity, scope, description, codes in ROLES:
        role, _ = Role.objects.update_or_create(
            key=key, defaults={"name": name, "identity": identity, "scope": scope, "description": description}
        )
        role.permissions.set(Permission.objects.filter(code__in=codes))
        roles[key] = role
    users = {}
    for email, name, kind, dept, role_keys in ACCOUNTS:
        user = User.objects.filter(email=email).first()
        if user is None:
            user = User.objects.create_user(email=email, password=password, name=name, kind=kind)
        user.name, user.kind, user.department, user.is_active = name, kind, depts.get(dept), True
        user.save()
        user.roles.set([roles[k] for k in role_keys])
        users[email.split("@")[0]] = user
    Department.objects.filter(code="cs").update(manager=users["cs-lead"])
    Department.objects.filter(code="hq").update(manager=users["manager"])
    invalidate(User.objects.values_list("pk", flat=True))
    return {"departments": depts, "roles": roles, "users": users}
