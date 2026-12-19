"""第 1 期測試用的小型商店資料：一個分類、兩個 SKU、兩位客戶（一位綁前台帳號）、幾張訂單。"""

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from backoffice.domain.catalog.models import SKU, Category, Product
from backoffice.domain.customers.models import Customer
from backoffice.domain.orders.models import Order, OrderLine, Shipment


def build(users) -> dict:
    top = Category.objects.create(code="apparel", name="服飾")
    leaf = Category.objects.create(code="apparel-tops", name="上衣", parent=top)
    product = Product.objects.create(code="AP-TEE-001", name="有機棉 T 恤", category=leaf)
    tee_m = SKU.objects.create(
        product=product,
        code="AP-TEE-001-01",
        options={"尺寸": "M"},
        list_price=Decimal("690"),
        cost=Decimal("280"),
    )
    coat_p = Product.objects.create(code="AP-COAT-001", name="羊毛大衣", category=leaf)
    coat = SKU.objects.create(
        product=coat_p, code="AP-COAT-001", list_price=Decimal("5980"), cost=Decimal("2400")
    )
    me = Customer.objects.create(
        number="C-000000",
        user=users["customer"],
        name="林小晴",
        email="customer@demo.test",
        phone="0912-345-678",
        address="台北市大安區復興南路一段 100 號",
        tier="gold",
    )
    other = Customer.objects.create(
        number="C-000001", name="王大明", email="wang@example.com", phone="0922-111-222"
    )
    now = timezone.now()

    def order(customer, number, sku, qty, *, delivered_days_ago=None, status=Order.Status.COMPLETED):
        o = Order.objects.create(
            number=number,
            customer=customer,
            status=status,
            total=sku.list_price * qty,
            subtotal=sku.list_price * qty,
            placed_at=now - timedelta(days=10),
            payment_status=Order.PaymentStatus.PAID,
        )
        line = OrderLine.objects.create(
            order=o,
            sku=sku,
            sku_code=sku.code,
            product_name=sku.product.name,
            options=sku.options,
            quantity=qty,
            unit_price=sku.list_price,
            line_total=sku.list_price * qty,
        )
        if delivered_days_ago is not None or status == Order.Status.SHIPPED:
            Shipment.objects.create(
                order=o,
                carrier="黑貓宅急便",
                tracking_no="123",
                status=Shipment.Status.DELIVERED
                if delivered_days_ago is not None
                else Shipment.Status.IN_TRANSIT,
                delivered_at=now - timedelta(days=delivered_days_ago)
                if delivered_days_ago is not None
                else None,
            )
        return o, line

    recent, recent_line = order(me, "O-TEST-0001", tee_m, 2, delivered_days_ago=2)
    old, _ = order(me, "O-TEST-0002", tee_m, 1, delivered_days_ago=30)
    shipping, _ = order(me, "O-TEST-0003", coat, 1, status=Order.Status.SHIPPED)
    others, other_line = order(other, "O-TEST-0004", coat, 1, delivered_days_ago=1)
    return {
        "tee": tee_m,
        "coat": coat,
        "me": me,
        "other": other,
        "recent": recent,
        "recent_line": recent_line,
        "old": old,
        "shipping": shipping,
        "others": others,
        "other_line": other_line,
    }
