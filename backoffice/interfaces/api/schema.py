"""OpenAPI：每個操作帶 x-permission，文件頁上直接看得到「這支要什麼權限」，權限矩陣測試也從這裡讀。"""

from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.openapi import AutoSchema

from backoffice.foundation.core.registry import LOGIN, PUBLIC

from . import deprecation
from .permissions import required_perm


class BackofficeAutoSchema(AutoSchema):
    def get_operation(self, path, path_regex, path_prefix, method, registry):
        operation = super().get_operation(path, path_regex, path_prefix, method, registry)
        if operation is None:
            return None
        code = required_perm(self.view)
        operation["x-permission"] = (
            {LOGIN: "authenticated", PUBLIC: "public"}.get(code, code) if code else code
        )
        action = getattr(self.view, "action", None) or self.method.lower()
        dep = deprecation.for_view(type(self.view), action)
        if dep is not None:
            operation["deprecated"] = True
            operation["x-sunset"] = dep.sunset.isoformat()
            if dep.successor:
                operation["x-successor"] = dep.successor
        return operation

    def get_tags(self):
        return [getattr(self.view, "api_tag", None) or super().get_tags()[0]]


class PATScheme(OpenApiAuthenticationExtension):
    target_class = "backoffice.interfaces.api.auth.PATAuthentication"
    name = "bearerAuth"

    def get_security_definition(self, auto_schema):
        return {
            "type": "http",
            "scheme": "bearer",
            "description": "個人存取權杖，格式 bo_pat_…；有效權限 = 角色權限碼 ∩ 權杖 scope",
        }
