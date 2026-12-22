"""給畫面讀日誌：即時尾段、載入更早的、下載成文字。權限由呼叫端（view）先檢查。"""

from __future__ import annotations

import datetime
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

from django.utils import timezone

from . import archive, live
from .collector import LEVELS

PAGE = 200
QUIET_WARN_SECONDS = 60
FILTERS = {"": 0, "warning": LEVELS["WARNING"], "error": LEVELS["ERROR"]}


def passes(entry: dict, level: str) -> bool:
    if entry.get("l") == "NOTE":
        return True
    return LEVELS.get(entry.get("l", "INFO"), 20) >= FILTERS.get(level, 0)


@dataclass
class Batch:
    entries: list[dict] = field(default_factory=list)
    last_seq: int = 0  # 下次輪詢帶這個
    gap: int = 0  # 上次看到的和這批第一行之間，有幾行已經不在尾段裡（太快被擠掉）
    live_ok: bool = True
    quiet_seconds: int = 0  # 執行中但最新一行是多久以前寫的（worker 可能已經被重啟）


def recent(run, after: int = 0, level: str = "") -> Batch:
    """after 之後的行。執行中讀 Redis 尾段；結束後讀資料庫的最後 200 行。

    有篩等級時改讀「警告以上」那份（Redis 的 :alerts 或 log_alerts），不然最後 200 行裡可能一個錯誤都沒有。
    """
    entries: list[dict]
    live_ok = run.log_live_ok
    alerts = bool(level)
    if run.is_active:
        try:
            entries = live.backend().read(run.pk, alerts=alerts)
        except Exception:
            entries, live_ok = [], False
        if not entries:
            # Redis 沒有這個任務的尾段（Redis 重啟被清空，或 worker 早就停了、key 已過期）：
            # 退回資料庫裡上一次回報進度時存的最後 200 行，至少看得到停在哪
            entries = list((run.log_alerts if alerts else run.log_tail) or [])
    else:
        entries = list((run.log_alerts if alerts else run.log_tail) or [])
        # 剛結束的 10 分鐘內 Redis 尾段還在，而且比資料庫的 200 行長：
        # 畫面最後一次輪詢可能落後超過 200 行，先用 Redis 補，免得中間出現「沒顯示」
        if after and entries and entries[0]["s"] > after + 1:
            try:
                recent_live = live.backend().read(run.pk, alerts=alerts)
            except Exception:
                recent_live = []
            if (
                recent_live
                and recent_live[-1]["s"] >= entries[-1]["s"]
                and recent_live[0]["s"] < entries[0]["s"]
            ):
                entries = recent_live
    newer = [e for e in entries if e["s"] > after]
    if not after and len(newer) > PAGE:
        newer = newer[-PAGE:]
    gap = 0
    if not alerts and newer and after and newer[0]["s"] > after + 1:
        gap = newer[0]["s"] - after - 1
    last = max([after, *(e["s"] for e in newer)])
    quiet = 0
    if run.is_active:
        timeline = entries
        if alerts:  # 警告以上那份不代表任務還有沒有在動，改看完整尾段的最後一行
            try:
                timeline = live.backend().read(run.pk) or list(run.log_tail or [])
            except Exception:
                timeline = list(run.log_tail or [])
        latest = timeline[-1].get("t") if timeline else None
        if latest is None and run.started_at:
            latest = run.started_at.timestamp()
        if latest:
            quiet = max(0, int(time.time() - latest))
    return Batch([e for e in newer if passes(e, level)], last, gap, live_ok, quiet)


def earlier(run, before: int, level: str = "") -> tuple[list[dict], bool]:
    """before 之前的 200 行（從完整日誌讀，只解壓需要的分段）。回傳 (行, 還有沒有更早的)。

    有篩等級時往前翻到湊滿 200 行符合的為止；分段數有上限（每任務行數上限），最差也只是讀完整份。
    """
    chunks = run.log_chunks or []
    if not chunks:
        return [], False
    if not level:
        entries = archive.before(chunks, before, PAGE)
        more = bool(entries) and entries[0]["s"] > chunks[0]["first"] and not entries[0].get("gone")
        return entries, more
    found: list[dict] = []
    cursor = before
    while cursor > chunks[0]["first"] and len(found) < PAGE:
        window = archive.before(chunks, cursor, PAGE * 5)
        if not window:
            break
        if window[0].get("gone"):
            found = [window[0]] + [e for e in window[1:] if passes(e, level) and e["l"] != "NOTE"] + found
            cursor = chunks[0]["first"]
            break
        found = [e for e in window if passes(e, level) and e["l"] != "NOTE"] + found
        cursor = window[0]["s"]
    more = cursor > chunks[0]["first"]
    return found[-PAGE:], more


def local_time(ts) -> str:
    if ts is None:
        return ""
    dt = timezone.localtime(datetime.datetime.fromtimestamp(ts, tz=datetime.UTC))
    return dt.strftime("%m-%d %H:%M:%S.") + f"{dt.microsecond // 1000:03d}"


def format_line(e: dict) -> str:
    level = e.get("l", "")
    head = f"{local_time(e.get('t'))} {level:<7} "
    if level == "NOTE":
        return f"{head}… {e['m']} …"
    name = e.get("n") or ""
    return f"{head}[{name}] {e['m']}" if name else f"{head}{e['m']}"


def iter_text(run) -> Iterator[str]:
    """下載用：一段一段解壓、一行一行吐，記憶體裡同時只有一段。"""
    yield f"# {run.display_name}（{run.get_status_display()}）\n"
    yield f"# 任務編號 {run.pk}，共 {run.log_lines:,} 行，錯誤 {run.log_errors}、警告 {run.log_warnings}"
    yield f"，略過 {run.log_skipped:,} 行\n" if run.log_skipped else "\n"
    if run.is_active:
        yield "# 任務還在執行：這是目前已經封存的部分，最近 15 秒內的行可能還沒寫進來\n"
    if run.log_chunks:
        for e in archive.iter_entries(run.log_chunks):
            yield format_line(e) + "\n"
    elif run.log_tail:
        why = "已過保留期限" if run.log_purged_at else "沒有寫出完整日誌"
        yield f"# 完整日誌{why}，以下是最後 {len(run.log_tail)} 行\n"
        for e in run.log_tail:
            yield format_line(e) + "\n"
    else:
        yield "# 這個任務沒有日誌\n"
