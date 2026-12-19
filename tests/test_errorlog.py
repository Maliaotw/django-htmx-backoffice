"""伺服器錯誤會記一份到快取，超管在「錯誤紀錄」頁看得到。"""

import logging

from django.test import RequestFactory

from backoffice.foundation.core import errorlog
from tests.conftest import login_as


def _boom():
    raise ValueError("示範用的錯誤 secret=hunter2")


def test_server_error_shows_up_for_superadmin(demo, client):
    errorlog.clear()
    request = RequestFactory().post("/console/logout/", {"password": "不該被記下"})
    try:
        _boom()
    except ValueError:
        logging.getLogger("django.request").error(
            "Internal Server Error: %s",
            request.path,
            exc_info=True,
            extra={"request": request, "status_code": 500},
        )
    [entry] = errorlog.recent()
    assert entry["path"] == "/console/logout/" and entry["method"] == "POST" and entry["status"] == 500
    assert entry["exception"].startswith("ValueError") and "_boom" in entry["trace"]
    assert "不該被記下" not in str(entry)  # 不記送出的內容

    login_as(client, demo["superadmin"], "superadmin")
    page = client.get("/superadmin/errors/").content.decode()
    assert "POST /console/logout/" in page and "ValueError" in page
    assert client.post("/superadmin/errors/", HTTP_HX_REQUEST="true").status_code == 204
    assert errorlog.recent() == []


def test_warnings_are_not_recorded():
    errorlog.clear()
    logging.getLogger("backoffice").warning("只是警告")
    assert errorlog.recent() == []


def test_staff_cannot_open_error_log(demo, client):
    login_as(client, demo["manager"], "console")
    assert client.get("/superadmin/errors/").status_code in (302, 403)
