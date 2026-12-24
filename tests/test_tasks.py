"""任務中心：執行紀錄、進度、失敗、取消、重試、non_reentrant 鎖、完成通知、結果下載。"""

from typing import Any, cast

import pytest
from django.core.cache import cache

from backoffice.platform.notifications.models import Notification
from backoffice.platform.tasks import services
from backoffice.platform.tasks.base import TrackedTask
from backoffice.platform.tasks.jobs import demo_report, purge_results
from backoffice.platform.tasks.models import TaskRun
from tests.conftest import login_as

pytestmark = pytest.mark.django_db


def run(user, django_capture_on_commit_callbacks, **params):
    with django_capture_on_commit_callbacks(execute=True):
        r = services.submit(user, demo_report, seconds=0, **params)
    r.refresh_from_db()
    return r


def test_success_records_everything_and_notifies(demo, django_capture_on_commit_callbacks):
    r = run(demo["agent"], django_capture_on_commit_callbacks, rows=3)
    assert r.status == "succeeded" and r.progress == 100
    assert r.result == {"rows": 3}
    assert r.duration_ms is not None and r.started_at and r.finished_at
    assert r.result_file.name.endswith(".csv")
    assert r.department == demo["agent"].department
    n = Notification.objects.get(recipient=demo["agent"])
    assert n.type == "tasks.finished" and "示範" in n.title


def test_failure_is_recorded_and_retry_succeeds(demo, django_capture_on_commit_callbacks):
    r = run(demo["agent"], django_capture_on_commit_callbacks, fail=True)
    assert r.status == "failed" and "示範用的失敗" in r.error
    assert Notification.objects.filter(type="tasks.failed").count() == 1
    TaskRun.objects.filter(pk=r.pk).update(params={**r.params, "fail": False})
    r.refresh_from_db()
    with django_capture_on_commit_callbacks(execute=True):
        services.retry(demo["agent"], r)
    r.refresh_from_db()
    assert r.status == "succeeded" and r.retries == 1


def test_non_reentrant_skips_second_run(demo, django_capture_on_commit_callbacks):
    owner = str(demo["agent"].pk)
    cache.add(demo_report.lock_key({"owner": owner}), "someone-else", 60)
    r = run(demo["agent"], django_capture_on_commit_callbacks, owner=owner)
    assert r.status == "cancelled" and "正在執行" in r.error


def test_cancel_before_run_and_permissions(demo, django_capture_on_commit_callbacks):
    r = services.submit(demo["agent"], demo_report)  # 還沒提交交易，所以停在排隊中
    assert services.cancel(demo["agent"], r)
    r.refresh_from_db()
    assert r.status == "cancelled"
    # 別部門的人沒有 tasks.run.manage：看不到也取消不了
    from backoffice.foundation.accounts.exceptions import MissingPermission

    with pytest.raises(MissingPermission):
        services.cancel(demo["sales"], r)
    # 客服主管有 tasks.run.manage 且範圍含客服一組
    assert services.visible_runs(demo["cs-lead"], department=True).filter(pk=r.pk).exists()
    assert not services.visible_runs(demo["manager"], department=False).filter(pk=r.pk).exists()


def test_progress_raises_when_cancelled(demo):
    class Fake(TrackedTask):
        name = "test.fake"

    task = Fake()
    r = TaskRun.objects.create(task_name="x", display_name="x", status="cancelled")
    task.run_record = r
    from backoffice.platform.tasks.base import TaskCancelled

    with pytest.raises(TaskCancelled):
        task.progress(10)


def test_task_center_pages_and_polling(client, demo, django_capture_on_commit_callbacks):
    login_as(client, demo["agent"])
    with django_capture_on_commit_callbacks(execute=False):
        r = client.post("/console/tasks/demo/", HTTP_HX_REQUEST="true")
    assert r.status_code == 200
    run_ = TaskRun.objects.get()
    row = client.get(f"/console/tasks/{run_.pk}/row/")
    assert row.status_code == 200  # 還在排隊：繼續輪詢
    TaskRun.objects.filter(pk=run_.pk).update(status="succeeded")
    assert client.get(f"/console/tasks/{run_.pk}/row/").status_code == 286  # 結束就停止輪詢


def test_download_rechecks_owner_and_expiry(client, demo, django_capture_on_commit_callbacks):
    r = run(demo["agent"], django_capture_on_commit_callbacks)
    login_as(client, demo["agent"])
    assert client.get(f"/console/tasks/{r.pk}/download/").status_code == 200
    login_as(client, demo["sales"])
    assert client.get(f"/console/tasks/{r.pk}/download/").status_code == 404
    from django.utils import timezone

    TaskRun.objects.filter(pk=r.pk).update(finished_at=timezone.now() - timezone.timedelta(days=8))
    login_as(client, demo["agent"])
    resp = client.get(f"/console/tasks/{r.pk}/download/", follow=True)
    assert resp.redirect_chain[-1][0] == f"/console/tasks/{r.pk}/"
    assert "超過保留期限" in resp.content.decode()


def test_download_when_result_file_is_gone(client, demo, django_capture_on_commit_callbacks):
    """重新部署清掉本機檔案後：列表和明細不給下載鈕，舊連結回到明細說明原因，不是 500。"""
    r = run(demo["agent"], django_capture_on_commit_callbacks)
    r.result_file.storage.delete(r.result_file.name)
    login_as(client, demo["agent"])
    resp = client.get(f"/console/tasks/{r.pk}/download/", follow=True)
    assert resp.status_code == 200
    assert resp.redirect_chain[-1][0] == f"/console/tasks/{r.pk}/"
    body = resp.content.decode()
    assert "結果檔已經不在了" in body
    assert "下載結果檔" not in body
    listing = client.get("/console/tasks/").content.decode()
    assert "結果檔已不在" in listing
    assert f"/console/tasks/{r.pk}/download/" not in listing


def test_purge_removes_expired_files(demo, django_capture_on_commit_callbacks):
    from django.utils import timezone

    r = run(demo["agent"], django_capture_on_commit_callbacks)
    TaskRun.objects.filter(pk=r.pk).update(finished_at=timezone.now() - timezone.timedelta(days=8))
    result = purge_results.apply().get()
    assert result == {"purged": 1, "logs_purged": 1}
    r.refresh_from_db()
    assert not r.result_file
    assert r.log_chunks == [] and r.log_purged_at is not None and r.log_tail  # 摘要與最後幾行留著
    # beat 觸發的任務也留下一筆執行紀錄
    assert TaskRun.objects.filter(task_name="tasks.purge_results", status="succeeded").exists()


def test_beat_schedule_comes_from_settings(demo):
    from backoffice.platform.sysconfig.services import set_many
    from backoffice.platform.tasks.schedule import build_schedule

    set_many(demo["superadmin"], {"tasks.purge_hour": "5"})
    schedule = build_schedule()["tasks.purge_results"]["schedule"]
    assert schedule.hour == {5}


def test_cancel_right_after_worker_picks_it_up_stays_cancelled(
    demo, django_capture_on_commit_callbacks, monkeypatch
):
    """worker 讀到「排隊中」之後、改成「執行中」之前按了取消：不能被蓋回執行中再跑完。"""
    from backoffice.platform.tasks import base

    real_add = base.cache.add

    def add_then_cancel(key, value, timeout=None):
        TaskRun.objects.filter(pk=value).update(status=TaskRun.Status.CANCELLED)  # 使用者剛好按了取消
        return real_add(key, value, timeout)

    monkeypatch.setattr(base.cache, "add", add_then_cancel)
    r = run(demo["agent"], django_capture_on_commit_callbacks, owner=str(demo["agent"].pk))
    assert r.status == "cancelled" and r.started_at is None and r.result == {}
    assert not r.result_file
    lock = cast(Any, demo_report).lock_key({"owner": str(demo["agent"].pk)})
    assert cache.get(lock) is None  # 鎖有放掉
