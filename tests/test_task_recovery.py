"""遺失的任務：佇列被清空（例如 Redis 免費版重啟）或 worker 中途被停掉時，任務不會自己恢復。"""

from datetime import timedelta

from django.core.management import call_command
from django.utils import timezone

from backoffice.platform.notifications.models import Notification
from backoffice.platform.tasks import services
from backoffice.platform.tasks.models import TaskRun


def _run(owner, status, **times):
    return TaskRun.objects.create(
        task_name="tasks.demo_report", display_name="示範", owner=owner, status=status, **times
    )


def test_recover_marks_only_stale_runs_failed_and_notifies_owner(demo):
    me = demo["manager"]
    now = timezone.now()
    old_queued = _run(me, "queued", created_at=now - timedelta(minutes=30))
    new_queued = _run(me, "queued", created_at=now - timedelta(minutes=2))
    old_running = _run(
        me, "running", created_at=now - timedelta(hours=3), started_at=now - timedelta(hours=2)
    )
    new_running = _run(
        me, "running", created_at=now - timedelta(minutes=5), started_at=now - timedelta(minutes=5)
    )
    done = _run(me, "succeeded", created_at=now - timedelta(days=1))
    assert services.recover_stale(now) == {"queued": 1, "running": 1}
    statuses = {r.pk: r.status for r in TaskRun.objects.all()}
    assert statuses[old_queued.pk] == statuses[old_running.pk] == "failed"
    assert statuses[new_queued.pk] == "queued" and statuses[new_running.pk] == "running"
    assert statuses[done.pk] == "succeeded"
    assert "請按重試" in TaskRun.objects.get(pk=old_queued.pk).error
    assert Notification.objects.filter(recipient=me, type="tasks.failed").count() == 2
    # 再跑一次不會重複通知
    assert services.recover_stale(now) == {"queued": 0, "running": 0}


def test_recover_command_runs_at_startup(demo, capsys):
    _run(demo["manager"], "queued", created_at=timezone.now() - timedelta(hours=1))
    call_command("recover_tasks")
    assert "排隊中 1 筆" in capsys.readouterr().out


def test_recover_task_is_scheduled():
    from backoffice.platform.tasks.schedule import PERIODIC

    assert PERIODIC["tasks.recover_stale"].every_minutes_setting == "tasks.recover_every_minutes"
