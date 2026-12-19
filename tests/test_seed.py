"""示範資料：灌得起來、數量合理、可重灌、--if-stale 不會重灌新資料、示範權杖可重算。"""

import pytest
from django.core.management import call_command

from backoffice.domain.aftersales.models import AISuggestionReview, Ticket
from backoffice.domain.catalog.models import SKU
from backoffice.domain.customers.models import Customer
from backoffice.domain.orders.models import Order
from backoffice.foundation.accounts.models import PersonalAccessToken, User
from backoffice.foundation.accounts.services import tokens
from backoffice.integration.demo.models import DemoState

pytestmark = pytest.mark.django_db


def test_seed_demo_full_and_stale_guard(django_capture_on_commit_callbacks):
    call_command("seed_demo", "--customers", "60", verbosity=0)
    assert SKU.objects.count() >= 140
    assert Customer.objects.count() == 61  # 60 位 + 示範顧客林小晴
    assert Order.objects.filter(customer__number="C-000000").count() >= 3
    assert Ticket.objects.count() >= 300
    assert AISuggestionReview.objects.count() >= 200
    # 庫存：流水帳累計等於結存，沒有負數；刻意低於安全庫存的有 5 個；進貨單各種狀態都有
    from django.db.models import Sum

    from backoffice.domain.inventory.models import PurchaseOrder, StockCount, StockLevel, StockMovement

    for lv in StockLevel.objects.all():
        agg = StockMovement.objects.filter(sku=lv.sku, warehouse=lv.warehouse).aggregate(
            q=Sum("quantity"), r=Sum("reserved_delta")
        )
        assert (agg["q"], agg["r"]) == (lv.on_hand, lv.reserved)
    assert not StockMovement.objects.filter(on_hand_after__lt=0).exists()
    assert sum(1 for lv in StockLevel.objects.filter(warehouse__kind="normal") if lv.is_low) >= 3
    assert set(PurchaseOrder.objects.values_list("status", flat=True)) >= {
        "draft",
        "ordered",
        "partial",
        "received",
    }
    assert set(StockCount.objects.values_list("status", flat=True)) == {"approved", "review"}
    state = DemoState.objects.get()
    first = state.last_reset_at
    # 示範權杖可以由密鑰重算，示範站頁面才能顯示
    agent = User.objects.get(email="agent@demo.test")
    plain = tokens.demo_plaintext(agent.email, first)
    assert tokens.authenticate(plain).user == agent
    assert PersonalAccessToken.objects.filter(is_demo=True).count() == 2

    call_command("seed_demo", "--if-stale", "20", verbosity=0)
    assert DemoState.objects.get().last_reset_at == first  # 新的資料不重灌
    ticket_ids = set(Ticket.objects.values_list("pk", flat=True))

    call_command("seed_demo", "--customers", "60", verbosity=0)  # 強制重灌
    assert DemoState.objects.get().last_reset_at > first
    assert not ticket_ids & set(Ticket.objects.values_list("pk", flat=True))
    assert Ticket.objects.count() >= 300
    assert tokens.authenticate(plain) is None  # 舊示範權杖跟著失效


def test_seed_refuses_in_prod(settings):
    from django.core.management.base import CommandError

    settings.ENVIRONMENT = "prod"
    with pytest.raises(CommandError):
        call_command("seed_demo", verbosity=0)


def test_daily_reset_task_only_runs_on_demo_site(settings):
    from backoffice.integration.demo.tasks import reset_demo

    assert reset_demo.run() == "略過：不是示範站"  # 排程觸發，但不是示範站
    settings.ENVIRONMENT = "prod"
    assert reset_demo.run(manual=True) == "略過：不是示範站"  # 正式環境手動也不跑


def test_reset_leaves_one_audit_entry_after_wiping(db, settings, monkeypatch):
    from backoffice.foundation.core.models import AuditLog
    from backoffice.integration.demo import reset
    from backoffice.integration.demo.tasks import reset_demo

    settings.ENVIRONMENT = "demo"
    monkeypatch.setattr(reset, "seed_all", lambda **kw: {"tickets": 0})
    reset_demo.run(manual=True, requested_by="系統管理者")
    entry = AuditLog.objects.get(action="示範資料.重置完成")
    assert "系統管理者 手動觸發" in entry.target_repr
