"""晴木選物後台模板。

分層（由下往上，只能往下 import，由 import-linter 在 CI 強制）：

- foundation：core（基底 model、稽核、事件、註冊表）與 accounts（使用者、部門、角色、權限碼）
- platform：任務中心、通知中心、系統設定等「業務 app 註冊、平台負責執行」的模組
- domain：業務 app（第 1 期起：catalog、customers、orders、aftersales…）
- integration：跨業務流程（flows）
- interfaces：web（前台 portal、後台 console、超級管理員 superadmin），第 1 期加 api
"""
