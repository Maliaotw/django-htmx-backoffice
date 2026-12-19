from backoffice.foundation.core import registry as r

r.permission(
    "orders.order.view", "檢視訂單", module=__name__, description="第 1 期只讀：列表、明細、付款與出貨狀態"
)
r.permission("portal.order.view", "看自己的訂單", identity=r.PORTAL, module=__name__)
