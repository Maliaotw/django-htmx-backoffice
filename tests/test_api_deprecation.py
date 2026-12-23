"""API 棄用規則：棄用的端點回 Deprecation／Sunset／Link 標頭，過了下線日回 410，OpenAPI 標 deprecated。"""

from datetime import UTC, datetime

import pytest
from django.core import checks
from django.utils.http import http_date

pytestmark = [pytest.mark.django_db, pytest.mark.urls("tests.deprecation_urls")]


def _ts(d) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp())


def test_deprecated_endpoint_announces_itself(client):
    from tests.deprecation_urls import SINCE, SUNSET

    r = client.get("/api/v1/old-thing")
    assert r.status_code == 200
    assert r["Deprecation"] == f"@{_ts(SINCE)}"  # RFC 9745
    assert r["Sunset"] == http_date(_ts(SUNSET))  # RFC 8594
    assert '</api/v1/new-thing>; rel="successor-version"' in r["Link"]
    assert 'rel="deprecation"' in r["Link"]


def test_only_the_deprecated_action_is_marked(client):
    assert "Deprecation" not in client.get("/api/v1/mixed")
    r = client.get("/api/v1/mixed/7")
    assert r.status_code == 200 and "Deprecation" in r


def test_after_the_sunset_date_the_endpoint_is_gone(client):
    r = client.get("/api/v1/gone-thing")
    assert r.status_code == 410
    assert r["Content-Type"].startswith("application/problem+json")
    body = r.json()
    assert body["code"] == "endpoint_sunset"
    assert body["successor"] == "/api/v1/new-thing"


def test_openapi_marks_the_operation_deprecated():
    from drf_spectacular.generators import SchemaGenerator

    schema = SchemaGenerator(urlconf="tests.deprecation_urls").get_schema(request=None, public=True)
    op = schema["paths"]["/api/v1/old-thing"]["get"]
    assert op["deprecated"] is True and op["x-sunset"] == "2099-12-31"
    assert "deprecated" not in schema["paths"]["/api/v1/mixed"]["get"]
    assert schema["paths"]["/api/v1/mixed/{id}"]["get"]["deprecated"] is True


def test_system_check_requires_six_months_notice(settings):
    from backoffice.interfaces.api.checks import check_api_deprecations

    ids = [e.id for e in check_api_deprecations()]
    assert ids == ["backoffice.E013"]  # 只有 gone-thing：宣告棄用到下線不到 180 天
