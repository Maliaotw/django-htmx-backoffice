from backoffice.foundation.core import registry as r

r.permission("customers.customer.view", "檢視客戶", module=__name__)
r.permission(
    "customers.pii.view",
    "看客戶個資全文",
    sensitive=True,
    module=__name__,
    description="電話、Email、地址顯示全文；每次查看都寫稽核",
)
