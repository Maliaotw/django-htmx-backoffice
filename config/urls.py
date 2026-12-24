from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path

from backoffice.interfaces.web.shared import hooks_views
from backoffice.interfaces.web.shared.docs_views import DocsSiteView

urlpatterns = [
    path("docs/", DocsSiteView.as_view(), name="docs"),
    path("docs/<path:path>", DocsSiteView.as_view(), name="docs-file"),
    path("hooks/inbox/<uuid:endpoint_id>/", hooks_views.InboxView.as_view(), name="webhook-inbox"),
    path("api/v1/", include("backoffice.interfaces.api.urls")),
    path("console/", include("backoffice.interfaces.web.console.urls")),
    path("superadmin/", include("backoffice.interfaces.web.superadmin.urls")),
    path("", include("backoffice.interfaces.web.portal.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

handler404 = "backoffice.interfaces.web.shared.errors.not_found"
handler500 = "backoffice.interfaces.web.shared.errors.server_error"
