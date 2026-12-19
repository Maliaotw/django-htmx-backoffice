import pytest

from tests.conftest import login_as

CONSOLE_PAGES = [
    "/console/",
    "/console/tasks/",
    "/console/notifications/",
    "/console/me/",
    "/console/settings/",
    "/console/settings/people/",
    "/console/settings/people/departments/",
    "/console/settings/people/roles/",
]
SUPERADMIN_PAGES = [
    "/superadmin/",
    "/superadmin/permissions/",
    "/superadmin/audit/",
    "/superadmin/settings/",
    "/superadmin/me/",
    "/superadmin/notifications/",
]


@pytest.mark.parametrize("url", CONSOLE_PAGES)
def test_console_pages_render_for_manager(client, demo, url):
    login_as(client, demo["manager"])
    response = client.get(url)
    assert response.status_code == 200, response.content[:500]


@pytest.mark.parametrize("url", SUPERADMIN_PAGES)
def test_superadmin_pages_render(client, demo, url):
    login_as(client, demo["superadmin"], "superadmin")
    assert client.get(url).status_code == 200


@pytest.mark.parametrize("url", ["/me/orders/", "/me/profile/", "/me/notifications/"])
def test_portal_pages_render(client, demo, url):
    login_as(client, demo["customer"], "portal")
    assert client.get(url).status_code == 200


@pytest.mark.parametrize(
    "url", ["/accounts/login/", "/console/login/", "/superadmin/login/", "/accounts/register/"]
)
def test_public_pages(client, db, url):
    assert client.get(url).status_code == 200
