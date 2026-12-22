"""完整日誌：gzip 分段寫進 Django storage（別名 ``tasklogs``）。

為什麼分段：
- 寫入時只要在記憶體留一段（最多 CHUNK_BYTES），任務寫多少行都不會吃更多記憶體。
- 每段封存後就落地；worker 中途被砍掉，掉的只有還沒封存的那一段。
- 讀的時候按序號挑段，「載入更早的」只解壓需要的那一段，不用把整個檔案讀進來。
- 每段都是獨立的 gzip，直接接起來就是一個合法的 .gz，下載時串流解壓成文字。

storage 是 Django 的介面：本機與示範站是 FileSystemStorage（容器重啟會清掉，示範站可接受），
正式環境把 STORAGES["tasklogs"] 換成 S3／R2 的 backend 就好，這裡的程式不用改。
"""

from __future__ import annotations

import contextlib
import gzip
import io
import json
import time
from collections.abc import Iterator

from django.core.files.base import ContentFile
from django.core.files.storage import InvalidStorageError, storages

CHUNK_BYTES = 256 * 1024
CHUNK_SECONDS = 15


def storage():
    try:
        return storages["tasklogs"]
    except InvalidStorageError:
        return storages["default"]


class ChunkWriter:
    """一個任務一次執行的完整日誌。不是執行緒安全的，呼叫端（RunLog）負責上鎖。"""

    def __init__(
        self, run_id, attempt: int, *, chunk_bytes: int = CHUNK_BYTES, chunk_seconds: float = CHUNK_SECONDS
    ):
        self.run_id, self.attempt = run_id, attempt
        self.chunk_bytes, self.chunk_seconds = chunk_bytes, chunk_seconds
        self.chunks: list[dict] = []
        self.bytes = 0
        self._reset()

    def _reset(self):
        self.buf = io.BytesIO()
        self.first = self.last = None
        self.lines = 0
        self.opened = time.monotonic()

    def write(self, entries: list[dict]) -> bool:
        """寫進目前這段；滿了或放太久就封存。回傳這次有沒有封存新的一段。"""
        sealed = False
        for e in entries:
            data = (json.dumps(e, ensure_ascii=False) + "\n").encode()
            self.buf.write(data)
            self.bytes += len(data)
            self.lines += 1
            if self.first is None:
                self.first = e["s"]
            self.last = e["s"]
            if self.buf.tell() >= self.chunk_bytes:
                sealed = self.seal() or sealed
        if self.lines and time.monotonic() - self.opened >= self.chunk_seconds:
            sealed = self.seal() or sealed
        return sealed

    def seal(self) -> bool:
        if not self.lines:
            return False
        raw = self.buf.getvalue()
        name = f"task-logs/{self.run_id}/{self.attempt:02d}-{len(self.chunks) + 1:05d}.jsonl.gz"
        saved = storage().save(name, ContentFile(gzip.compress(raw, compresslevel=6)))
        self.chunks.append(
            {"name": saved, "first": self.first, "last": self.last, "lines": self.lines, "bytes": len(raw)}
        )
        self._reset()
        return True


def read_chunk(chunk: dict) -> list[dict]:
    with storage().open(chunk["name"], "rb") as fh:
        data = gzip.decompress(fh.read())
    return [json.loads(line) for line in data.decode().splitlines() if line]


def iter_entries(chunks: list[dict]) -> Iterator[dict]:
    """一段一段解壓，記憶體裡同時只有一段。"""
    for chunk in chunks:
        try:
            yield from read_chunk(chunk)
        except FileNotFoundError:
            yield {
                "s": chunk["first"],
                "t": None,
                "l": "NOTE",
                "n": "",
                "m": f"第 {chunk['first']}–{chunk['last']} 行的檔案已不存在（可能已過保留期限或服務重啟）",
            }


def gone_note(first: int, last: int) -> dict:
    return {
        "s": first,
        "t": None,
        "l": "NOTE",
        "n": "",
        "m": f"第 {first}–{last} 行的日誌檔已不存在（可能已過保留期限，或服務重新部署、重啟時被清掉）",
        "gone": True,
    }


def before(chunks: list[dict], seq: int, limit: int) -> list[dict]:
    """序號小於 seq 的最後 limit 行。從後面的段往前讀，夠了就停。"""
    out: list[dict] = []
    for chunk in reversed(chunks):
        if chunk["first"] >= seq:
            continue
        try:
            entries = [e for e in read_chunk(chunk) if e["s"] < seq]
        except FileNotFoundError:
            # 本機磁碟在重新部署後會被清空，通常更早的段也一起不見：給一行說明並停在這裡
            out = [gone_note(chunks[0]["first"], chunk["last"]), *out]
            break
        out = entries + out
        if len(out) >= limit:
            break
    return out[-limit:]


def delete(chunks: list[dict]) -> None:
    st = storage()
    for chunk in chunks:
        with contextlib.suppress(FileNotFoundError):
            st.delete(chunk["name"])
