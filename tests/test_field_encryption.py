"""個資欄位加密：手機和地址寫入資料庫前加密、讀出自動解密；用手機查人靠 HMAC 雜湊欄位；金鑰可以輪替。"""

import pytest
from django.core.exceptions import FieldError
from django.core.management import call_command
from django.db import connection
from django.test import Client

from backoffice.domain.customers.models import Customer
from backoffice.domain.orders.models import Order
from backoffice.foundation.core import crypto
from tests.conftest import login_as

pytestmark = pytest.mark.django_db

PHONE = "0912-345-678"
ADDRESS = "台北市大安區復興南路一段 100 號 5 樓"


def _raw(model, pk, column):
    with connection.cursor() as cur:
        cur.execute(f'SELECT "{column}" FROM "{model._meta.db_table}" WHERE id = %s', [pk])
        return cur.fetchone()[0]


@pytest.fixture
def customer(db):
    return Customer.objects.create(number="C-T00001", name="測試客戶", phone=PHONE, address=ADDRESS)


def test_database_holds_ciphertext_and_the_orm_reads_plaintext(customer):
    raw_phone, raw_address = _raw(Customer, customer.pk, "phone"), _raw(Customer, customer.pk, "address")
    assert raw_phone.startswith("fe1:") and "345" not in raw_phone
    assert raw_address.startswith("fe1:") and "復興" not in raw_address
    fresh = Customer.objects.get(pk=customer.pk)
    assert (fresh.phone, fresh.address) == (PHONE, ADDRESS)
    # 同一個值每次加密結果都不同（有隨機 IV），不能從密文看出兩人手機一樣
    other = Customer.objects.create(number="C-T00002", name="另一位", phone=PHONE)
    assert _raw(Customer, other.pk, "phone") != raw_phone


def test_blank_values_stay_blank(db):
    c = Customer.objects.create(number="C-T00003", name="沒留手機")
    assert _raw(Customer, c.pk, "phone") == ""
    assert Customer.objects.get(pk=c.pk).phone == ""


def test_encrypted_fields_cannot_be_searched_directly_but_the_hash_can(customer):
    with pytest.raises(FieldError, match="phone_hash"):
        list(Customer.objects.filter(phone__icontains="345"))
    with pytest.raises(FieldError):
        list(Customer.objects.filter(phone=PHONE))
    # 雜湊欄位：同一支手機不論有沒有減號都對得到
    assert Customer.objects.get(phone_hash=crypto.blind_index("0912345678")) == customer
    assert customer.phone_hash == crypto.blind_index(PHONE)
    assert PHONE not in customer.phone_hash


def test_hash_follows_updates_and_bulk_create(customer):
    from backoffice.domain.customers.services import update_own_contact
    from backoffice.foundation.accounts.models import User

    user = User.objects.create_user(email="c@example.com", password="x-123456789", name="c", kind="customer")
    customer.user = user
    customer.save(update_fields=["user"])
    update_own_contact(user, phone="0933-111-222", city="台中市", address="台中市西屯路 1 號")
    customer.refresh_from_db()
    assert customer.phone == "0933-111-222"
    assert customer.phone_hash == crypto.blind_index("0933111222")

    [c] = Customer.objects.bulk_create([Customer(number="C-T00009", name="批次", phone="0955-000-111")])
    assert Customer.objects.get(pk=c.pk).phone_hash == crypto.blind_index("0955000111")


def test_order_recipient_fields_are_encrypted(demo, shop):
    order = Order.objects.first()
    order.recipient_phone, order.shipping_address = PHONE, ADDRESS
    order.save(update_fields=["recipient_phone", "shipping_address"])
    assert _raw(Order, order.pk, "recipient_phone").startswith("fe1:")
    assert _raw(Order, order.pk, "shipping_address").startswith("fe1:")
    assert "fe1:" not in Order.objects.get(pk=order.pk).shipping_address


def test_rows_written_before_encryption_still_read_and_get_encrypted_on_rotation(customer, settings):
    with connection.cursor() as cur:
        cur.execute('UPDATE "customers_customer" SET phone = %s WHERE id = %s', ["0911-000-000", customer.pk])
    assert Customer.objects.get(pk=customer.pk).phone == "0911-000-000"  # 舊的明文照樣讀得出來
    call_command("rotate_field_keys", verbosity=0)
    assert _raw(Customer, customer.pk, "phone").startswith("fe1:")


def test_key_rotation(customer, settings):
    settings.FIELD_ENCRYPTION_KEYS = ["new-key-2027", "@secret_key"]  # 新金鑰放第一位，舊的（預設）留著解密
    assert Customer.objects.get(pk=customer.pk).phone == PHONE  # 舊金鑰加密的還讀得出來
    out = call_command("rotate_field_keys", "--check", verbosity=0)
    assert out.startswith("2 ")  # 手機和地址兩個值還是舊金鑰
    call_command("rotate_field_keys", verbosity=0)
    assert call_command("rotate_field_keys", "--check", verbosity=0).startswith("0 ")
    settings.FIELD_ENCRYPTION_KEYS = ["new-key-2027"]  # 拿掉舊金鑰也讀得出來
    assert Customer.objects.get(pk=customer.pk).address == ADDRESS


def test_the_list_of_encrypted_fields():
    """新增加密欄位時這裡要一起改，稽核、匯出、輪替都依這份清單。"""
    assert {f"{m._meta.label}.{f.name}" for m, f in crypto.encrypted_fields()} == {
        "customers.Customer.phone",
        "customers.Customer.address",
        "orders.Order.recipient_phone",
        "orders.Order.shipping_address",
        "webhooks.WebhookEndpoint.secret",
    }


def test_api_list_still_masks_and_detail_with_permission_shows_full(demo, shop):
    c = login_as(Client(), demo["manager"])
    customer = Customer.objects.exclude(phone="").first()
    listing = c.get("/api/v1/customers", {"q": customer.name}).json()["items"]
    row = next(r for r in listing if r["number"] == customer.number)
    assert row["phone"] != customer.phone and "•" in row["phone"]
    detail = c.get(f"/api/v1/customers/{customer.pk}").json()
    assert detail["phone"] == customer.phone


def test_console_search_by_full_phone_uses_the_hash(demo, shop):
    customer = Customer.objects.exclude(phone="").first()
    c = login_as(Client(), demo["manager"])
    r = c.get("/console/customers/", {"q": customer.phone.replace("-", "")})
    assert r.status_code == 200
    assert customer.number in r.content.decode()


def test_production_must_set_its_own_keys(settings):
    from backoffice.foundation.core.checks import check_field_encryption_keys

    settings.ENVIRONMENT = "prod"
    settings.FIELD_ENCRYPTION_KEYS, settings.FIELD_HASH_KEY = [], ""
    assert {e.id for e in check_field_encryption_keys()} == {"backoffice.E014", "backoffice.E015"}
    settings.FIELD_ENCRYPTION_KEYS, settings.FIELD_HASH_KEY = ["k-2027"], "h-2027"
    assert check_field_encryption_keys() == []


def test_api_search_by_full_phone_uses_the_hash(demo, shop):
    customer = Customer.objects.exclude(phone="").first()
    c = login_as(Client(), demo["manager"])
    items = c.get("/api/v1/customers", {"q": customer.phone}).json()["items"]
    assert [r["number"] for r in items] == [customer.number]
    assert items[0]["phone"] != customer.phone  # 用手機查到，列表照樣遮罩


def test_demo_wipe_does_not_need_the_old_key(demo, shop, settings):
    """示範站換了 SECRET_KEY（或另一個容器用了不同的金鑰）時，重置要能清掉解不開的舊資料。"""
    from backoffice.integration.demo import reset

    settings.FIELD_ENCRYPTION_KEYS = ["a-different-key"]
    with pytest.raises(crypto.FieldDecryptionError, match="FIELD_ENCRYPTION_KEYS"):
        list(Customer.objects.exclude(phone=""))  # 解不開時錯誤訊息講清楚原因
    reset.wipe()
    assert not Customer.all_objects.exists() and not Order.objects.exists()
