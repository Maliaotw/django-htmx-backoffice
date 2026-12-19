"""Prometheus 文字格式的指標。量不大，自己算就好，不另外裝 prometheus_client。"""

from __future__ import annotations

import os
import threading
from collections import defaultdict


def rss_bytes() -> int:
    try:
        with open("/proc/self/statm") as fh:
            return int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return 0


class Metrics:
    def __init__(self):
        self._lock = threading.Lock()
        self.requests: dict[tuple[str, int], int] = defaultdict(int)
        self.seconds: dict[str, float] = defaultdict(float)
        self.count: dict[str, int] = defaultdict(int)
        self.replays = 0

    def observe(self, path: str, status: int, seconds: float) -> None:
        with self._lock:
            self.requests[(path, status)] += 1
            self.seconds[path] += seconds
            self.count[path] += 1

    def render(self, idempotency) -> str:
        lines = [
            "# HELP ai_svc_requests_total 每個端點、每種狀態碼的請求數",
            "# TYPE ai_svc_requests_total counter",
        ]
        with self._lock:
            for (path, status), n in sorted(self.requests.items()):
                lines.append(f'ai_svc_requests_total{{path="{path}",status="{status}"}} {n}')
            lines += ["# HELP ai_svc_request_seconds 處理時間", "# TYPE ai_svc_request_seconds summary"]
            for path in sorted(self.count):
                lines.append(f'ai_svc_request_seconds_sum{{path="{path}"}} {self.seconds[path]:.6f}')
                lines.append(f'ai_svc_request_seconds_count{{path="{path}"}} {self.count[path]}')
            replays = self.replays
        lines += [
            "# HELP ai_svc_idempotent_replays_total 用 Idempotency-Key 直接回上次結果的次數",
            "# TYPE ai_svc_idempotent_replays_total counter",
            f"ai_svc_idempotent_replays_total {replays}",
            "# HELP ai_svc_idempotency_keys 目前記住的 Idempotency-Key 數",
            "# TYPE ai_svc_idempotency_keys gauge",
            f"ai_svc_idempotency_keys {len(idempotency)}",
            "# HELP process_resident_memory_bytes ai-svc 程序的常駐記憶體",
            "# TYPE process_resident_memory_bytes gauge",
            f"process_resident_memory_bytes {rss_bytes()}",
        ]
        return "\n".join(lines) + "\n"
