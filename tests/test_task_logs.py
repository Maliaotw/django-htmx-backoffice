"""任務執行日誌：寫入規則（等級、長度、行數上限、遮罩、批次）、三層儲存、失敗情境、畫面與權限。"""

import gzip
import logging
import uuid

import pytest
from celery import shared_task
from django.core.cache import cache

from backoffice.platform.sysconfig.services import set_many
from backoffice.platform.tasks import services
from backoffice.platform.tasks.base import TrackedTask
from backoffice.platform.tasks.jobs import demo_bulk_import, demo_report
from backoffice.platform.tasks.logs import archive, collector, live, reader
from backoffice.platform.tasks.logs.collector import RunLog
from backoffice.platform.tasks.logs.redact import redact
from backoffice.platform.tasks.models import TaskRun
from tests.conftest import login_as

log = logging.getLogger("tests.tasklog")


@pytest.fixture(autouse=True)
def _fresh_live():
    live.reset_backend()
    yield
    live.reset_backend()


def submit(user, task, capture, **params):
    with capture(execute=True):
        run = services.submit(user, task, **params)
    run.refresh_from_db()
    return run


# ── 寫入規則 ─────────────────────────────────────────


def test_redact_secrets_and_pii():
    text = redact(
        "token=abc123 password: hunter2 Authorization: Bearer eyJ.x.y bo_pat_ZZZ sk-abcdefghij "
        "postgres://u:pw@db/x buyer.lin@example.com 0912-345-678 0912345678"
    )
    for secret in ("abc123", "hunter2", "eyJ.x.y", "ZZZ", "abcdefghij", ":pw@", "buyer.lin", "345"):
        assert secret not in text
    assert "b***@example.com" in text and "0912-***-678" in text


def test_batches_cap_and_head_tail(tmp_path):
    rid = uuid.uuid4()
    pushes = []
    with RunLog(rid, max_lines=50, flusher=False) as rl:
        original = rl.live.push
        rl.live.push = lambda run_id, entries: (pushes.append(len(entries)), original(run_id, entries))
        log.debug("不會被存")
        for i in range(1, 301):
            log.info("第 %d 行", i)
        log.error("出事了")  # ERROR 立刻寫出
        assert pushes[-1] < 20 and rl.pending == []
        log.info("x" * 5000)
    s = rl.summary()
    assert s["log_lines"] == 302 and s["log_errors"] == 1
    assert max(pushes) <= collector.BATCH_LINES
    lines = list(archive.iter_entries(s["log_chunks"]))
    messages = [e["m"] for e in lines]
    assert messages[:3] == ["第 1 行", "第 2 行", "第 3 行"]  # 開頭
    note = next(e for e in lines if e["l"] == "NOTE")
    assert "略過 52 行" in note["m"]  # 302 - 50（開頭）- 200（尾段）
    assert s["log_skipped"] == 52
    assert messages[-1].startswith("x" * 100) and "截斷" in messages[-1]  # 每行有長度上限
    assert [e["s"] for e in lines] == sorted(e["s"] for e in lines)  # 序號一路遞增
    assert len(s["log_tail"]) == collector.TAIL_KEEP and s["log_tail"][-1]["s"] == 302


def test_logs_outside_a_task_are_ignored():
    collector.install_handler()
    log.info("網頁請求裡的 log")
    assert collector.current() is None


def test_archive_reads_only_needed_chunks(monkeypatch):
    writer = archive.ChunkWriter(uuid.uuid4(), 0, chunk_bytes=2000)
    writer.write(
        [{"s": i, "t": 0, "l": "INFO", "n": "", "m": f"line {i:04d} " + "y" * 40} for i in range(1, 501)]
    )
    writer.seal()
    chunks = writer.chunks
    assert len(chunks) > 5
    with archive.storage().open(chunks[0]["name"], "rb") as fh:
        assert gzip.decompress(fh.read()).startswith(b'{"s": 1')
    opened = []
    real = archive.read_chunk
    monkeypatch.setattr(archive, "read_chunk", lambda c: (opened.append(c["name"]), real(c))[1])
    got = archive.before(chunks, 480, 10)
    assert [e["s"] for e in got] == list(range(470, 480))
    assert len(opened) <= 2
    archive.delete(chunks)
    assert not archive.storage().exists(chunks[0]["name"])


# ── 整個流程 ─────────────────────────────────────────


def test_bulk_import_demo_end_to_end(demo, django_capture_on_commit_callbacks):
    set_many(demo["superadmin"], {"tasks.log_max_lines": "300"})
    r = submit(
        demo["agent"],
        demo_bulk_import,
        django_capture_on_commit_callbacks,
        rows=3000,
        seconds=0,
        detail_every=1,
    )
    assert r.status == "succeeded"
    assert r.result["rows"] == 3000 and r.result["errors"] >= 1
    assert r.log_lines > 3000 and r.log_skipped > 0 and r.log_errors == 1 and r.log_warnings >= 1
    assert r.result_file.name.endswith(".csv")  # 錯誤報告
    text = "".join(reader.iter_text(r))
    assert "開始執行：示範：模擬大量匯入" in text
    assert "檢查圖片 batch-01" in text  # 執行緒裡的 log 也對到任務（copy_context）
    assert "demo-abc123secret" not in text and "buyer.lin@" not in text and "token=***" in text
    assert "略過" in text and "執行完成" in text
    assert "DEBUG" not in text


def test_failure_logs_traceback_and_keeps_summary(demo, django_capture_on_commit_callbacks):
    r = submit(demo["agent"], demo_report, django_capture_on_commit_callbacks, seconds=0, fail=True)
    assert r.status == "failed" and r.log_errors == 1
    tail = r.log_tail[-1]
    assert tail["l"] == "ERROR" and "RuntimeError: 示範用的失敗" in tail["m"] and "Traceback" in tail["m"]


def test_live_tail_outage_keeps_full_log(demo, django_capture_on_commit_callbacks, monkeypatch):
    def broken(*a, **k):
        raise ConnectionError("redis down")

    monkeypatch.setattr(live.backend(), "push", broken)
    r = submit(demo["agent"], demo_report, django_capture_on_commit_callbacks, seconds=0)
    assert r.status == "succeeded" and r.log_live_ok is False
    assert "執行完成" in "".join(reader.iter_text(r))


SEEN: dict = {}


@shared_task(bind=True, base=TrackedTask, name="tests.tasklog_probe")
def probe(self):
    log.info("一行")
    self.progress(50)
    SEEN.update(TaskRun.objects.filter(pk=self.run_record.pk).values("log_lines", "log_tail").get())


def test_progress_persists_summary_while_running(demo):
    """worker 被砍掉時，畫面至少看得到最後一次回報進度時的摘要。"""
    probe.apply()
    assert SEEN["log_lines"] == 2 and SEEN["log_tail"][-1]["m"] == "一行"


def test_retry_starts_a_fresh_log(demo, django_capture_on_commit_callbacks):
    r = submit(demo["agent"], demo_report, django_capture_on_commit_callbacks, seconds=0, fail=True)
    old = r.log_chunks
    assert old and archive.storage().exists(old[0]["name"])
    TaskRun.objects.filter(pk=r.pk).update(params={**r.params, "fail": False})
    r.refresh_from_db()
    with django_capture_on_commit_callbacks(execute=True):
        services.retry(demo["agent"], r)
    r.refresh_from_db()
    assert r.status == "succeeded" and r.log_errors == 0
    assert not archive.storage().exists(old[0]["name"])
    assert "（第 2 次）" in r.log_tail[0]["m"]


# ── 畫面 ─────────────────────────────────────────────


def test_detail_poll_earlier_download_and_permissions(client, demo, django_capture_on_commit_callbacks):
    set_many(demo["superadmin"], {"tasks.log_max_lines": "400"})
    r = submit(
        demo["agent"],
        demo_bulk_import,
        django_capture_on_commit_callbacks,
        rows=1500,
        seconds=0,
        detail_every=1,
    )
    login_as(client, demo["agent"])
    page = client.get(f"/console/tasks/{r.pk}/")
    assert page.status_code == 200
    html = page.content.decode()
    assert "執行日誌" in html and "載入更早的 200 行" in html and "執行完成" in html
    assert 'id="log-poller"' in html and "every 2s" not in html  # 結束了就不輪詢

    last = r.log_tail[-1]["s"]
    poll = client.get(f"/console/tasks/{r.pk}/log/?after={last - 3}")
    assert poll.status_code == 286 and poll.content.decode().count("data-seq=") == 3

    # 只看錯誤：讀警告以上那份，不受「最後 200 行」限制（唯一鍵衝突在第 900 列）
    errors_only = client.get(f"/console/tasks/{r.pk}/?level=error", HTTP_HX_REQUEST="true").content.decode()
    seg = errors_only.split('id="log-lines"')[1]
    assert "唯一鍵衝突" in seg and ">警告<" not in seg
    warnings = client.get(f"/console/tasks/{r.pk}/?level=warning", HTTP_HX_REQUEST="true").content.decode()
    assert ">警告<" in warnings.split('id="log-lines"')[1]

    first = r.log_tail[0]["s"]
    earlier = client.get(f"/console/tasks/{r.pk}/log/earlier/?before={first}").content.decode()
    assert earlier.count("data-seq=") == 200 and "afterbegin:#log-earlier-lines" in earlier

    download = client.get(f"/console/tasks/{r.pk}/log/download/")
    assert download.status_code == 200 and download.streaming
    body = b"".join(download.streaming_content).decode()
    assert "略過" in body and "開始執行" in body

    # 別部門、沒有管理權限的人看不到
    client.logout()
    login_as(client, demo["sales"])
    for url in ("", "log/", "log/earlier/?before=10", "log/download/"):
        assert client.get(f"/console/tasks/{r.pk}/{url}").status_code == 404


def test_running_task_polls_live_tail(client, demo):
    run = TaskRun.objects.create(
        task_name="x", display_name="執行中的任務", owner=demo["agent"], status=TaskRun.Status.RUNNING
    )
    live.backend().push(
        run.pk, [{"s": i, "t": 0, "l": "INFO", "n": "", "m": f"行 {i}"} for i in range(1, 11)]
    )
    login_as(client, demo["agent"])
    html = client.get(f"/console/tasks/{run.pk}/").content.decode()
    assert "every 2s" in html and "after=10" in html
    live.backend().push(run.pk, [{"s": 11, "t": 0, "l": "WARNING", "n": "", "m": "新的一行"}])
    poll = client.get(f"/console/tasks/{run.pk}/log/?after=10")
    body = poll.content.decode()
    assert (
        poll.status_code == 200
        and "新的一行" in body
        and "after=11" in body
        and "beforeend:#log-lines" in body
    )
    assert (
        "新的一行"
        in client.get(f"/console/tasks/{run.pk}/?level=warning", HTTP_HX_REQUEST="true").content.decode()
    )
    # 尾段被擠掉的行：畫面會說中間有幾行沒顯示
    live.backend().push(run.pk, [{"s": i, "t": 0, "l": "INFO", "n": "", "m": "x"} for i in range(12, 700)])
    assert "中間" in client.get(f"/console/tasks/{run.pk}/log/?after=11").content.decode()


def test_bulk_import_button_redirects_to_detail(
    client, demo, django_capture_on_commit_callbacks, monkeypatch
):
    monkeypatch.setattr(demo_bulk_import, "apply_async", lambda **kw: type("R", (), {"id": "x"})())
    login_as(client, demo["agent"])
    with django_capture_on_commit_callbacks(execute=True):
        resp = client.post("/console/tasks/demo/bulk-import/", HTTP_HX_REQUEST="true")
    run = TaskRun.objects.get(task_name="tasks.demo_bulk_import")
    assert resp["HX-Redirect"] == f"/console/tasks/{run.pk}/"
    cache.clear()


def test_last_poll_after_finish_uses_live_tail_to_avoid_gap(client, demo):
    """結束時資料庫只留 200 行；畫面落後超過 200 行時，Redis 尾段（結束後還留 10 分鐘）補上中間那段。"""
    entries = [{"s": i, "t": 0, "l": "INFO", "n": "", "m": f"行 {i}"} for i in range(1, 451)]
    run = TaskRun.objects.create(
        task_name="x",
        display_name="剛結束",
        owner=demo["agent"],
        status=TaskRun.Status.SUCCEEDED,
        log_tail=entries[-200:],
    )
    live.backend().push(run.pk, entries)
    login_as(client, demo["agent"])
    body = client.get(f"/console/tasks/{run.pk}/log/?after=100").content.decode()
    assert "中間" not in body and body.count("data-seq=") == 350


def test_list_and_row_polling_do_not_load_log_bodies(demo):
    deferred, is_defer = services.visible_runs(demo["agent"]).query.deferred_loading
    assert is_defer and {"log_tail", "log_alerts", "log_chunks"} <= set(deferred)
    assert not services.visible_runs(demo["agent"], with_logs=True).query.deferred_loading[0]


def test_quiet_running_task_is_flagged(client, demo):
    """執行中但超過 60 秒沒有新日誌（例如部署時 worker 被砍掉）：畫面提醒，不用等遺失任務檢查。"""
    import time

    run = TaskRun.objects.create(
        task_name="x", display_name="卡住", owner=demo["agent"], status=TaskRun.Status.RUNNING
    )
    live.backend().push(run.pk, [{"s": 1, "t": time.time() - 120, "l": "INFO", "n": "", "m": "最後一行"}])
    login_as(client, demo["agent"])
    assert "秒沒有新的日誌" in client.get(f"/console/tasks/{run.pk}/").content.decode()
    assert "秒沒有新的日誌" in client.get(f"/console/tasks/{run.pk}/log/?after=1").content.decode()
    live.backend().push(run.pk, [{"s": 2, "t": time.time(), "l": "INFO", "n": "", "m": "又動了"}])
    assert "秒沒有新的日誌" not in client.get(f"/console/tasks/{run.pk}/log/?after=2").content.decode()


def test_running_task_falls_back_to_saved_tail_when_redis_is_empty(client, demo):
    """worker 被砍掉、Redis 又被清空：畫面改讀上一次回報進度時存的最後幾行，並提醒很久沒動了。"""
    import time

    tail = [
        {"s": i, "t": time.time() - 300, "l": "INFO", "n": "", "m": f"存下的第 {i} 行"} for i in range(1, 4)
    ]
    run = TaskRun.objects.create(
        task_name="x", display_name="斷掉", owner=demo["agent"], status=TaskRun.Status.RUNNING, log_tail=tail
    )
    login_as(client, demo["agent"])
    html = client.get(f"/console/tasks/{run.pk}/").content.decode()
    assert "存下的第 3 行" in html and "秒沒有新的日誌" in html


def test_earlier_and_download_after_log_files_are_wiped(client, demo, django_capture_on_commit_callbacks):
    """重新部署清掉本機日誌檔後：「載入更早的」給一行說明並停下，下載仍可用，都不是 500。"""
    from backoffice.platform.tasks.logs import archive

    set_many(demo["superadmin"], {"tasks.log_max_lines": "400"})
    r = submit(
        demo["agent"],
        demo_bulk_import,
        django_capture_on_commit_callbacks,
        rows=1500,
        seconds=0,
        detail_every=1,
    )
    archive.delete(r.log_chunks)
    login_as(client, demo["agent"])
    first = r.log_tail[0]["s"]
    earlier = client.get(f"/console/tasks/{r.pk}/log/earlier/?before={first}")
    assert earlier.status_code == 200
    html = earlier.content.decode()
    assert "日誌檔已不存在" in html and "載入更早的" not in html
    filtered = client.get(f"/console/tasks/{r.pk}/log/earlier/?before={first}&level=warning").content.decode()
    assert "日誌檔已不存在" in filtered
    download = client.get(f"/console/tasks/{r.pk}/log/download/")
    assert download.status_code == 200
    assert "已不存在" in b"".join(download.streaming_content).decode()
