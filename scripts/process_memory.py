"""列出容器內每個程序的記憶體，量 all-in-one 的記憶體用量：

    docker exec all-in-one python scripts/process_memory.py [--fail-on-oom]

RSS 會把共用分頁重複計算；PSS 把共用分頁平分給共用的程序，合計最接近容器實際用量。
有 cgroup 資訊時（docker、Render 這類容器）也印出目前用量、最高用量與 OOM 砍過幾次程序；
`--fail-on-oom` 在 OOM 砍過程序時以非零結束（CI 用來擋記憶體超量）。

只讀 /proc 與 /sys/fs/cgroup，不需要 ps（slim 映像沒有）。
"""

import sys
from pathlib import Path

MB = 1024 * 1024


def _kb(path: Path, key: str) -> int:
    for line in path.read_text().splitlines():
        if line.startswith(key):
            return int(line.split()[1])
    raise ValueError(key)


def processes() -> list[tuple[int, int, str, str]]:
    """(PSS KB, RSS KB, pid, 指令)，PSS 由大到小。"""
    rows = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            cmd = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode().strip()
            rss = _kb(proc / "status", "VmRSS:")
        except (OSError, ValueError):
            continue
        try:
            pss = _kb(proc / "smaps_rollup", "Pss:")
        except (OSError, ValueError):
            pss = rss
        if cmd:
            rows.append((pss, rss, proc.name, cmd[:90]))
    return sorted(rows, reverse=True)


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def cgroup() -> dict[str, int]:
    """容器的記憶體用量（bytes）。

    cgroup v2 讀 /sys/fs/cgroup/memory.*，v1 讀 /sys/fs/cgroup/memory/memory.*。
    """
    v2 = Path("/sys/fs/cgroup")
    if (v2 / "memory.current").exists():
        base, events = v2, "memory.events"
        files = {"current": "memory.current", "peak": "memory.peak", "limit": "memory.max"}
    else:
        base, events = v2 / "memory", "memory.oom_control"
        files = {
            "current": "memory.usage_in_bytes",
            "peak": "memory.max_usage_in_bytes",
            "limit": "memory.limit_in_bytes",
        }
    info = {key: int(v) for key, name in files.items() if (v := _read(base / name)).isdigit()}
    for line in _read(base / events).splitlines():
        name, _, value = line.partition(" ")
        if name == "oom_kill" and value.isdigit():
            info["oom_kill"] = int(value)
    return info


def main() -> int:
    rows = processes()
    print("    PSS      RSS     PID  指令（MB）")
    for pss, rss, pid, cmd in rows:
        print(f"{pss / 1024:7.1f}  {rss / 1024:7.1f}  {pid:>6}  {cmd}")
    total_pss, total_rss = sum(r[0] for r in rows) / 1024, sum(r[1] for r in rows) / 1024
    print(f"{total_pss:7.1f}  {total_rss:7.1f}          合計（看 PSS；RSS 會重複算共用分頁）")
    info = cgroup()
    if info:
        labels = (("current", "目前"), ("peak", "最高"))
        parts = [f"{label} {info[key] / MB:.0f} MB" for key, label in labels if key in info]
        limit = info.get("limit")
        parts.append(f"上限 {limit / MB:.0f} MB" if limit and limit < 1 << 50 else "沒有上限")
        parts.append(f"OOM 砍過 {info.get('oom_kill', '?')} 次程序")
        print("容器（cgroup）：" + "、".join(parts))
    if "--fail-on-oom" in sys.argv and info.get("oom_kill", 0) > 0:
        print("容器記憶體超過上限，OOM 砍過程序", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
