"""列出容器內每個程序的常駐記憶體（RSS），量 all-in-one 的記憶體用：

    docker exec all-in-one python scripts/process_memory.py

只讀 /proc，不需要 ps（slim 映像沒有）。
"""

from pathlib import Path


def main() -> None:
    rows, total = [], 0
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            cmd = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode().strip()
            rss = next(
                int(line.split()[1])
                for line in (proc / "status").read_text().splitlines()
                if line.startswith("VmRSS:")
            )
        except (OSError, StopIteration, ValueError):
            continue
        if cmd:
            rows.append((rss, proc.name, cmd[:90]))
            total += rss
    for rss, pid, cmd in sorted(rows, reverse=True):
        print(f"{rss / 1024:7.1f} MB  {pid:>6}  {cmd}")
    print(f"{total / 1024:7.1f} MB  合計（共用的分頁會重複計算，實際用量比這個少）")


if __name__ == "__main__":
    main()
