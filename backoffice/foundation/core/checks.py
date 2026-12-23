"""Django system checks：擋下 view 沒宣告權限、宣告不存在的碼、身分不合、正式環境開著示範登入。"""

from django.conf import settings
from django.core import checks

from . import catalog, registry


@checks.register(checks.Tags.security, "backoffice")
def check_view_permissions(app_configs=None, **kwargs):
    errors = []
    perms = registry.permissions()
    for page in catalog.pages():
        where = f"{page.route}（{page.view_path}）"
        code = page.required_perm
        if code is None:
            errors.append(
                checks.Error(
                    f"view 沒宣告權限碼：{where}",
                    hint="在 view 上設 required_perm；公開頁要明寫 PUBLIC，只需登入寫 LOGIN。",
                    id="backoffice.E001",
                )
            )
            continue
        if code in (registry.PUBLIC, registry.LOGIN):
            continue
        definition = perms.get(code)
        if definition is None:
            errors.append(
                checks.Error(
                    f"宣告了不存在的權限碼 {code!r}：{where}",
                    hint="先在 app 的 registry.py 用 registry.permission() 宣告。",
                    id="backoffice.E002",
                )
            )
        elif page.realm and definition.identity != page.realm:
            errors.append(
                checks.Error(
                    f"{registry.IDENTITIES[page.realm]}頁面用了"
                    f"{registry.IDENTITIES[definition.identity]}的權限碼 {code}：{where}",
                    id="backoffice.E003",
                )
            )
    return errors


@checks.register(checks.Tags.security, "backoffice", deploy=False)
def check_demo_mode(app_configs=None, **kwargs):
    if getattr(settings, "ENVIRONMENT", "dev") == "prod" and getattr(settings, "DEMO_MODE", False):
        return [
            checks.Error(
                "正式環境開著示範一鍵登入（DEMO_MODE）",
                hint="正式環境把 DEMO_MODE 設為 False；公開 demo 站請用 ENVIRONMENT=demo。",
                id="backoffice.E004",
            )
        ]
    return []


@checks.register(checks.Tags.security, "backoffice", deploy=False)
def check_field_encryption_keys(app_configs=None, **kwargs):
    """正式環境不能用 SECRET_KEY 導出的預設欄位加密金鑰：換 SECRET_KEY 會讓所有個資讀不出來。"""
    if getattr(settings, "ENVIRONMENT", "dev") != "prod":
        return []
    problems = []
    keys = [k.strip() for k in getattr(settings, "FIELD_ENCRYPTION_KEYS", []) if k.strip()]
    if not keys or keys[0] == "@secret_key":
        problems.append(
            checks.Error(
                "正式環境沒有設 FIELD_ENCRYPTION_KEYS（個資欄位加密金鑰）",
                hint="設一把長亂數字串；從預設金鑰搬過來時先設「新金鑰,@secret_key」再跑 rotate_field_keys。",
                id="backoffice.E014",
            )
        )
    if not getattr(settings, "FIELD_HASH_KEY", ""):
        problems.append(
            checks.Error(
                "正式環境沒有設 FIELD_HASH_KEY（手機雜湊金鑰）",
                hint="設一把和加密金鑰不同的長亂數字串，設好後跑 rotate_field_keys --rehash。",
                id="backoffice.E015",
            )
        )
    return problems
