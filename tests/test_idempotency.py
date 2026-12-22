"""Idempotency-Key 同時重送：同一把 key 同時送好幾次，也只能建一張單。

要真的多條連線同時打，所以用 transaction=True 和真的 Postgres。
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection, connections, transaction
from rest_framework.test import APIClient

from backoffice.domain.customers.models import Customer
from backoffice.domain.inventory.models import Warehouse
from backoffice.domain.orders.models import Order
from backoffice.foundation.accounts.models import Department
from tests.test_inventory import stock

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="要真的 Postgres"),
]

BODY = {
    "recipient_name": "王小姐",
    "recipient_phone": "02-2345-6789",
    "shipping_address": "台北市信義區松仁路 1 號",
    "payment_method": "電話刷卡（已授權）",
}


@pytest.fixture
def ready(demo, shop):
    Customer.objects.filter(pk=shop["other"].pk).update(city="台北市")
    north = Warehouse.objects.create(
        code="WH-N", name="北倉", department=Department.objects.get(code="wh-north"), sort_order=1
    )
    with transaction.atomic():
        stock(shop["coat"], north, 20)
    return {
        **BODY,
        "customer": shop["other"].number,
        "items": [{"sku_code": shop["coat"].code, "quantity": 1}],
    }


def test_same_key_sent_ten_times_at_once_creates_one_order(demo, ready):
    """10 個請求同一把 key 一起送：資料庫只多 1 張單；其他的回 409（還在處理）或重播第一次的結果。"""
    start = threading.Barrier(10, timeout=10)

    def send(i):
        try:
            api = APIClient()
            api.force_authenticate(demo["agent"])
            start.wait()
            r = api.post("/api/v1/orders", ready, format="json", HTTP_IDEMPOTENCY_KEY="checkout-42")
            body = r.json()
            return r.status_code, body.get("number") or body.get("code"), r.get("Idempotent-Replayed")
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(send, range(10)))

    assert Order.objects.filter(channel="phone").count() == 1, results
    created = [r for r in results if r[0] == 201 and r[2] is None]
    assert len(created) == 1, results
    for status, what, replayed in (r for r in results if r is not created[0]):
        assert (status == 201 and replayed == "true" and what == created[0][1]) or (
            status == 409 and what == "idempotency_in_progress"
        ), results


def test_failed_request_frees_the_key_for_a_retry(demo, ready, shop):
    """第一次失敗（例如客戶編號打錯）不佔住 key，修正後用同一把 key 重送可以成功。"""
    api = APIClient()
    api.force_authenticate(demo["agent"])
    bad = api.post(
        "/api/v1/orders", {**ready, "customer": "C-999999"}, format="json", HTTP_IDEMPOTENCY_KEY="k1"
    )
    assert bad.status_code == 422
    ok = api.post("/api/v1/orders", ready, format="json", HTTP_IDEMPOTENCY_KEY="k1")
    assert ok.status_code == 201 and ok.get("Idempotent-Replayed") is None
