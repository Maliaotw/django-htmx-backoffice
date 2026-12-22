"""並發控制：同時搶最後一件庫存不能超賣、品項順序相反的兩張單不能互相卡死。

這些測試要真的 Postgres 和真的多條連線，所以用 transaction=True（每個測試結束清空資料表，比一般測試慢）。
每條執行緒用自己的資料庫連線，結束時關掉。
"""

from __future__ import annotations

import contextlib
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection, connections, transaction
from rest_framework.test import APIClient

from backoffice.domain.customers.models import Customer
from backoffice.domain.inventory import services as inventory
from backoffice.domain.inventory.models import StockLevel, StockMovement, Warehouse
from backoffice.domain.orders.models import Order
from backoffice.foundation.accounts.models import Department
from tests.test_inventory import stock as _stock

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="要真的 Postgres 的列鎖"),
]

ORDER = {
    "recipient_name": "王小姐",
    "recipient_phone": "02-2345-6789",
    "shipping_address": "台北市信義區松仁路 1 號",
    "payment_method": "電話刷卡（已授權）",
}


@pytest.fixture
def north(demo, shop):
    Customer.objects.filter(pk=shop["other"].pk).update(city="台北市")
    return Warehouse.objects.create(
        code="WH-N", name="北倉", department=Department.objects.get(code="wh-north"), sort_order=1
    )


def stock(sku, warehouse, qty):
    with transaction.atomic():  # transaction=True 的測試沒有外層交易，鎖要自己包
        return _stock(sku, warehouse, qty)


def _in_thread(fn):
    def run(*args):
        try:
            return fn(*args)
        finally:
            connections.close_all()

    return run


def test_twenty_buyers_race_for_the_last_coat_only_one_wins(demo, shop, north):
    """在庫 1 件，20 個請求同時用 API 代客下單：只能成立 1 張，其餘回 422 庫存不夠，沒有 500。"""
    level = stock(shop["coat"], north, 1)
    agent = demo["agent"]
    start = threading.Barrier(20, timeout=10)

    @_in_thread
    def buy(i):
        api = APIClient()
        api.force_authenticate(agent)
        start.wait()  # 20 條一起出發
        body = {"customer": shop["other"].number, "items": [{"sku_code": shop["coat"].code, "quantity": 1}]}
        r = api.post("/api/v1/orders", {**body, **ORDER}, format="json")
        return r.status_code, r.json().get("code")

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(buy, range(20)))

    statuses = sorted(s for s, _ in results)
    assert statuses.count(201) == 1, results
    assert statuses.count(422) == 19, results
    level.refresh_from_db()
    assert (level.on_hand, level.reserved) == (1, 1)
    assert StockMovement.objects.filter(sku=shop["coat"], type="sale_reserve").count() == 1
    assert Order.objects.filter(channel="phone").count() == 1


def test_reserving_items_in_opposite_order_does_not_deadlock(demo, shop, north, monkeypatch):
    """A 單先 T 恤再大衣、B 單先大衣再 T 恤，同時在出貨倉預留。

    鎖的順序跟著購物車走的話，兩邊各鎖住第一個品項、再等對方手上的那個 → Postgres 偵測到死結、
    砍掉其中一個交易。測試在「鎖完第一個品項」之後讓兩條執行緒會合一下，確保真的會交錯；
    鎖順序一致時另一邊會卡在第一把鎖，會合等到逾時就繼續。

    直接打 inventory 這層：代客下單目前會先被訂單編號的序列列鎖排成一列（見 docs 的並發控制頁），
    所以從 place_order 進來碰不到這個交錯，但換貨、之後的前台下單或批次匯入都會直接走這裡。
    """
    stock(shop["coat"], north, 5)
    stock(shop["tee"], north, 5)
    met = threading.Barrier(2, timeout=2)
    original = inventory.record_reserve
    seen = threading.local()

    def reserve_then_meet(*args, **kwargs):
        movement = original(*args, **kwargs)
        if not getattr(seen, "first_done", False):
            seen.first_done = True
            with contextlib.suppress(threading.BrokenBarrierError):
                met.wait()
        return movement

    monkeypatch.setattr(inventory, "record_reserve", reserve_then_meet)

    @_in_thread
    def reserve(lines, ref):
        try:
            with transaction.atomic():
                inventory.record_reserve_many(lines, north, source_type="order", source_ref=ref)
            return "ok"
        except Exception as exc:  # 要看到是哪一種錯
            return f"{type(exc).__name__}: {exc}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                reserve,
                [[(shop["tee"], 1), (shop["coat"], 1)], [(shop["coat"], 1), (shop["tee"], 1)]],
                ["A", "B"],
            )
        )

    assert results == ["ok", "ok"], results
    assert StockLevel.objects.get(sku=shop["coat"], warehouse=north).reserved == 2
    assert StockLevel.objects.get(sku=shop["tee"], warehouse=north).reserved == 2


def test_twenty_reservations_race_at_the_stock_layer(demo, shop, north):
    """同一件事少了訂單編號那一層排隊：20 個交易直接搶預留，只靠庫存列鎖也只能成功 1 個。"""
    level = stock(shop["coat"], north, 1)
    start = threading.Barrier(20, timeout=10)

    @_in_thread
    def reserve(i):
        start.wait()
        try:
            with transaction.atomic():
                inventory.record_reserve(shop["coat"], north, 1, source_type="order", source_ref=f"R{i}")
            return "ok"
        except Exception as exc:
            return type(exc).__name__

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(reserve, range(20)))

    assert results.count("ok") == 1, results
    assert results.count("DomainError") == 19, results
    level.refresh_from_db()
    assert (level.on_hand, level.reserved) == (1, 1)
