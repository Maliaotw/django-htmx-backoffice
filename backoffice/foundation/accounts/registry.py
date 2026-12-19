from backoffice.foundation.core import registry as r

r.permission("accounts.user.view", "檢視人員與部門", description="部門、人員與角色頁")
r.permission(
    "accounts.user.edit", "管理人員", sensitive=True, description="邀請、編輯、停用人員，指派既有角色"
)
r.permission(
    "accounts.role.edit",
    "編輯角色與權限碼",
    identity=r.SUPERADMIN,
    sensitive=True,
    description="權限矩陣：角色加減權限碼、建立角色",
)
r.permission("accounts.audit.view", "查詢稽核紀錄", identity=r.SUPERADMIN)

r.scope_rule("accounts.user", department_field="department")

r.notification_type("accounts.role_changed", "權限變更")
