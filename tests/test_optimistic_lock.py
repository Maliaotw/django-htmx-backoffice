"""商品（SKU）編輯的純樂觀鎖：不鎖列，`UPDATE ... WHERE version = n`，影響 0 筆就是別人先改了。

對照工單、價格規則的做法（先 select_for_update 鎖列再比版本），見 docs 的「並發控制」頁。
"""

from decimal import Decimal
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from backoffice.domain.catalog import services
from backoffice.domain.catalog.models import SKU
from backoffice.foundation.core.exceptions import StaleVersion
from tests.conftest import login_as
from tests.test_api import API, client_for

pytestmark = pytest.mark.django_db
HX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}


def test_second_editor_with_old_copy_is_rejected(demo, shop):
    """兩個人各自打開同一個商品（都是版本 1）：先存的成功、版本變 2；後存的拿舊版本被擋，資料是第一個人的。"""
    alice = SKU.objects.get(pk=shop["tee"].pk)
    bob = SKU.objects.get(pk=shop["tee"].pk)
    assert alice.version == bob.version == 1

    services.update_sku(demo["manager"], alice, list_price=Decimal("750"))
    with pytest.raises(StaleVersion):
        services.update_sku(demo["purchaser"], bob, list_price=Decimal("590"))

    fresh = SKU.objects.get(pk=shop["tee"].pk)
    assert fresh.list_price == Decimal("750") and fresh.version == 2


def test_update_takes_no_row_lock(demo, shop):
    """樂觀鎖的重點是不鎖：update_sku 的 SQL 裡沒有 FOR UPDATE，版本條件在 UPDATE 的 WHERE 裡。"""
    sku = SKU.objects.get(pk=shop["tee"].pk)
    with CaptureQueriesContext(connection) as queries:
        services.update_sku(demo["manager"], sku, list_price=Decimal("700"))
    sqls = [q["sql"] for q in queries.captured_queries]
    assert not any("FOR UPDATE" in s for s in sqls)
    assert any(s.startswith("UPDATE") and '"version"' in s.split("WHERE", 1)[-1] for s in sqls)


def test_batch_status_change_bumps_version_so_open_forms_notice(demo, shop):
    stale = SKU.objects.get(pk=shop["tee"].pk)
    services.set_status(demo["manager"], [SKU.objects.get(pk=shop["tee"].pk)], SKU.Status.INACTIVE)
    with pytest.raises(StaleVersion):
        services.update_sku(demo["manager"], stale, list_price=Decimal("700"))


def test_edit_page_rejects_stale_form(demo, shop):
    c = login_as(Client(), demo["manager"])
    url = f"/console/products/{shop['tee'].code}/"
    assert 'name="version" value="1"' in c.get(url).content.decode()
    form = {
        "name": "有機棉 T 恤",
        "category": shop["tee"].product.category_id,
        "list_price": "720",
        "cost": "280",
        "status": "active",
        "barcode": "",
        "version": "1",
    }
    assert c.post(url, form, **HX).status_code == 200
    stale = c.post(url, {**form, "list_price": "650"}, **HX)  # 還拿著版本 1 的分頁
    assert stale.status_code == 422 and "別人改過" in stale.content.decode()
    assert SKU.objects.get(pk=shop["tee"].pk).list_price == Decimal("720")


def test_api_patch_needs_if_match_and_rejects_stale_version(demo, shop):
    api = client_for(demo["manager"])
    url = f"{API}/skus/{shop['tee'].pk}"
    r = api.get(url)
    assert r["ETag"] == '"1"'
    assert api.patch(url, {"list_price": "710"}, format="json").status_code == 428
    ok = api.patch(url, {"list_price": "710"}, format="json", HTTP_IF_MATCH='"1"')
    assert ok.status_code == 200 and ok["ETag"] == '"2"' and ok.json()["list_price"]["amount"] == "710.00"
    stale = api.patch(url, {"list_price": "590"}, format="json", HTTP_IF_MATCH='"1"')
    assert stale.status_code == 412 and stale.json()["code"] == "precondition_failed"
    bad = api.patch(url, {"list_price": "0"}, format="json", HTTP_IF_MATCH='"2"')
    assert bad.status_code == 422
    assert client_for(demo["agent"]).patch(url, {"list_price": "1"}, format="json").status_code == 403
