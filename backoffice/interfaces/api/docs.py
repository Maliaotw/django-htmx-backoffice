"""文件頁 /api/v1/docs 與 /api/v1/openapi.json：公開示範站開放，正式環境只給登入的後台帳號看。"""

from django.conf import settings
from drf_spectacular.views import SpectacularJSONAPIView, SpectacularSwaggerView

from backoffice.foundation.core.registry import LOGIN, PUBLIC

from .permissions import HasPerm

DOCS_PERM = LOGIN if getattr(settings, "ENVIRONMENT", "dev") == "prod" else PUBLIC


class SchemaView(SpectacularJSONAPIView):
    required_perms = DOCS_PERM
    permission_classes = [HasPerm]
    api_tag = "docs"


class DocsView(SpectacularSwaggerView):
    required_perms = DOCS_PERM
    permission_classes = [HasPerm]
    api_tag = "docs"
