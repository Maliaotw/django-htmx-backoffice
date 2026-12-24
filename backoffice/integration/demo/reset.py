"""清空並重灌示範資料。只在 demo／dev／test 環境可以跑。"""

from __future__ import annotations

import random
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from backoffice.domain.aftersales.models import AISuggestionReview, Ticket, TicketEvent
from backoffice.domain.catalog.models import SKU, Category, Product
from backoffice.domain.customers.models import Customer
from backoffice.domain.orders.models import Order
from backoffice.foundation.accounts.models import Department, PersonalAccessToken, Role, TwoFactor, User
from backoffice.foundation.core.models import AuditLog, Sequence
from backoffice.platform.ai.models import AICall
from backoffice.platform.notifications.models import Notification, NotificationPreference
from backoffice.platform.sysconfig.models import Setting
from backoffice.platform.tasks.logs import archive as task_log_archive
from backoffice.platform.tasks.models import TaskRun

from . import business, org
from .models import DemoState

# 示範資料的形狀改了（新模組、新欄位）就加 1：部署後開機時會發現版本不同而重灌，不用等隔天清晨
SEED_VERSION = 10


class NotAllowed(RuntimeError):
    pass


def _check_env() -> None:
    if getattr(settings, "ENVIRONMENT", "dev") == "prod":
        raise NotAllowed("正式環境不能建立或重灌示範資料")


def is_stale(hours: float) -> bool:
    state = DemoState.objects.filter(key="default").first()
    if state is None or state.last_reset_at is None or not Customer.all_objects.exists():
        return True
    if (state.summary or {}).get("seed_version") != SEED_VERSION:
        return True
    return timezone.now() - state.last_reset_at > timedelta(hours=hours)


@transaction.atomic
def wipe() -> None:
    _check_env()
    AISuggestionReview.objects.all().delete()
    TicketEvent.objects.all().delete()
    Ticket.objects.all().delete()
    from backoffice.domain.catalog.models import Supplier
    from backoffice.domain.inventory import models as inv
    from backoffice.domain.orders.models import Refund
    from backoffice.domain.pricing.models import PriceRule
    from backoffice.integration.flows.models import ProcessedEvent
    from backoffice.platform.dataio.models import ImportJob

    ImportJob.objects.all().delete()
    from backoffice.domain.customers.models import Interaction, SegmentRun

    Interaction.objects.all().delete()
    SegmentRun.objects.all().delete()
    PriceRule.objects.all().delete()
    ProcessedEvent.objects.all().delete()
    Refund.objects.all().delete()
    inv.ReturnReceipt.objects.all().delete()
    inv.StockMovement.objects.all().delete()
    inv.StockCount.objects.all().delete()
    inv.GoodsReceipt.objects.all().delete()
    inv.PurchaseOrder.objects.all().delete()
    inv.StockLevel.objects.all().delete()
    inv.Warehouse.objects.all().delete()
    Supplier.objects.all().delete()
    # only("pk")：刪除時不載入加密欄位，金鑰換過（解不開舊密文）也清得掉
    Order.objects.only("pk").delete()
    Customer.all_objects.only("pk").delete()
    SKU.all_objects.all().delete()
    Product.all_objects.all().delete()
    for cat in Category.objects.order_by("-path"):
        cat.delete()
    AICall.objects.all().delete()
    from backoffice.foundation.core.models import OutboxEvent
    from backoffice.platform.webhooks.models import WebhookEndpoint

    WebhookEndpoint.objects.only("pk").delete()  # 投遞、收件匣跟著刪
    OutboxEvent.objects.all().delete()
    Notification.objects.all().delete()
    NotificationPreference.objects.all().delete()
    for chunks in TaskRun.objects.exclude(log_chunks=[]).values_list("log_chunks", flat=True):
        task_log_archive.delete(chunks)  # 完整日誌檔不在資料庫裡，要另外刪
    TaskRun.objects.all().delete()
    AuditLog.objects.all().delete()
    PersonalAccessToken.objects.all().delete()
    TwoFactor.objects.all().delete()  # 訪客幫示範帳號開的雙重驗證也要清掉
    Setting.objects.all().delete()
    Sequence.objects.all().delete()
    # 示範期間別人建立的帳號、角色、部門也一起還原
    User.objects.exclude(email__in=org.DEMO_EMAILS).delete()
    Role.objects.exclude(key__in=[r[0] for r in org.ROLES]).delete()
    keep = {d[0] for d in org.DEPARTMENTS}
    for dept in Department.objects.exclude(code__in=keep).order_by("-path"):
        dept.delete()


RESETTING_KEY = "bo:demo:resetting"
RESET_GRACE = 90  # 重置交易提交後，舊網址還在途中的請求再撐一下


def reset_in_progress() -> bool:
    """示範資料正在重灌（或剛重灌完）：頁面讀到一半資料被換掉時，用這個判斷要回「正在重置」而不是 500。"""
    from django.core.cache import cache

    return bool(cache.get(RESETTING_KEY))


def seed_all(
    *, customers: int = 2000, seed: int = 42, password: str = "demo-password-2026", log=print
) -> dict:
    from django.core.cache import cache

    _check_env()
    cache.set(RESETTING_KEY, 1, 15 * 60)
    try:
        return _seed_all(customers=customers, seed=seed, password=password, log=log)
    finally:
        cache.set(RESETTING_KEY, 1, RESET_GRACE)


def _seed_all(*, customers: int, seed: int, password: str, log) -> dict:
    rng = random.Random(seed)
    with transaction.atomic():
        wipe()
        o = org.seed_org(password)
        skus = business.seed_catalog()
        log(f"商品：{len(skus)} 個 SKU")
        stats = business.seed_customers_and_orders(
            rng, skus, customers=customers, demo_user=o["users"]["customer"]
        )
        log(f"客戶 {stats['customers']}、訂單 {stats['orders']}（購買行為來源：{stats['source']}）")
        from .crm_seed import align_tiers

        tiers = align_tiers()
        log(f"會員等級依消費設定：{tiers}")
        stats.update(business.seed_tickets(rng, staff=o["users"]))
        business.seed_demo_customer_ticket(o["users"])
        log(f"工單 {stats['tickets'] + 1}")
        from .inventory_seed import seed_inventory

        inv = seed_inventory(rng, skus, o["users"])
        log(f"庫存異動 {inv['movements']}、進貨單 {inv['purchase_orders']}、低庫存 {inv['low_stock']}")
        stats.update({f"inventory_{k}": v for k, v in inv.items()})
        from .returns_seed import seed_returns

        flows = seed_returns(o["users"])
        log(f"退換貨流程：{', '.join(f'{k} {v}' for k, v in flows.items())}")
        stats["returns"] = flows
        from .pricing_seed import seed_pricing

        price = seed_pricing(o["users"])
        log(f"價格規則 {price['rules']} 條（待核准 {price['pending']}）")
        stats["pricing"] = price
        from .crm_seed import seed_crm

        crm = seed_crm(o["users"])
        log(f"客戶分群：{crm['segment_customers']} 位有消費；互動紀錄 {crm['interactions']} 筆")
        stats["crm"] = crm
        from .webhooks_seed import seed_webhooks

        hooks = seed_webhooks()
        log(f"Webhook：內建收件匣 1 個（灌資料時的 {hooks['seed_events_skipped']} 筆事件不送）")
        from django.core.cache import cache

        from backoffice.foundation.accounts.services.tokens import issue_demo_token

        now = timezone.now()
        for key in ("agent", "cs-lead"):
            issue_demo_token(o["users"][key], now)
        cache.clear()
        DemoState.objects.update_or_create(
            key="default",
            defaults={
                "last_reset_at": now,
                "summary": {**stats, "skus": len(skus), "seed_version": SEED_VERSION},
            },
        )
    return stats
