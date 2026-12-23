"""只給 test_api_deprecation.py 用的網址：一支整支棄用、一支只棄用其中一個動作。"""

from datetime import date

from django.urls import include, path
from rest_framework.response import Response
from rest_framework.routers import SimpleRouter
from rest_framework.views import APIView

from backoffice.foundation.core.registry import PUBLIC
from backoffice.interfaces.api.deprecation import deprecated
from backoffice.interfaces.api.v1.base import BaseViewSet

SINCE = date(2026, 1, 1)
SUNSET = date(2099, 12, 31)


@deprecated(since=SINCE, sunset=SUNSET, successor="/api/v1/new-thing")
class OldThingView(APIView):
    required_perms = PUBLIC
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        return Response({"ok": True})


@deprecated(since=date(2025, 1, 1), sunset=date(2025, 3, 1), successor="/api/v1/new-thing")
class GoneThingView(OldThingView):
    """已經過了下線日；而且只給了兩個月，system check 會擋。"""


class MixedViewSet(BaseViewSet):
    required_perms = {"list": PUBLIC, "retrieve": PUBLIC}
    authentication_classes = []
    permission_classes = []
    lookup_value_regex = "[0-9]+"

    def list(self, request):
        return Response({"items": []})

    @deprecated(since=SINCE, sunset=SUNSET, successor="/api/v1/mixed")
    def retrieve(self, request, pk=None):
        return Response({"id": pk})


router = SimpleRouter(trailing_slash=False)
router.register("mixed", MixedViewSet, basename="mixed")

app_name = "api"
urlpatterns = [
    path(
        "api/v1/",
        include(
            (
                [
                    path("old-thing", OldThingView.as_view()),
                    path("gone-thing", GoneThingView.as_view()),
                    path("", include(router.urls)),
                ],
                "api",
            )
        ),
    ),
]
