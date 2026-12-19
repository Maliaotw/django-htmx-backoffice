from backoffice.foundation.core import registry as r

r.permission(
    "orders.order.view", "檢視訂單", module=__name__, description="第 1 期只讀：列表、明細、付款與出貨狀態"
)
r.permission("portal.order.view", "看自己的訂單", identity=r.PORTAL, module=__name__)
r.permission(
    "orders.refund.create",
    "退款",
    sensitive=True,
    module=__name__,
    description="售後工單驗收後退款；超過門檻的金額送主管核准",
)
r.permission(
    "orders.order.ship",
    "出貨",
    module=__name__,
    description="把已付款的訂單（含換貨出貨單）標成已出貨，同時扣庫存的保留量",
)
r.permission(
    "orders.order.create",
    "代客下單",
    module=__name__,
    description="電話或企業客戶下單；價格依價格規則自動算，畫面會寫出套用了哪些規則",
)
