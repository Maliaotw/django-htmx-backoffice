"""認證：同站用 session（DRF 的 SessionAuthentication，會檢查 CSRF），外部用個人存取權杖。"""

from rest_framework import authentication, exceptions

from backoffice.foundation.accounts.services import tokens


class PATAuthentication(authentication.BaseAuthentication):
    keyword = "Bearer"

    def authenticate(self, request):
        header = authentication.get_authorization_header(request).decode("latin-1")
        if not header:
            return None
        parts = header.split()
        if parts[0] != self.keyword:
            return None
        if len(parts) != 2:
            raise exceptions.AuthenticationFailed("Authorization 標頭格式不正確")
        token = tokens.authenticate(parts[1])
        if token is None:
            raise exceptions.AuthenticationFailed("權杖無效、已撤銷或已過期")
        user = token.user
        user._bo_token_scopes = list(token.scopes)  # 有效權限 = 角色的碼 ∩ scope
        user.__dict__.pop("_bo_grants", None)
        tokens.touch(token, request.META.get("REMOTE_ADDR"))
        return user, token

    def authenticate_header(self, request):
        return self.keyword
