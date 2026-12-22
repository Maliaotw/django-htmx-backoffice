"""寫進日誌前遮掉機密與個資。日誌會被下載、轉寄，寧可多遮。"""

from __future__ import annotations

import re

_RULES: list[tuple[re.Pattern[str], str]] = [
    # 網址裡的帳密：postgres://user:pass@host → postgres://user:***@host
    (re.compile(r"(?P<pre>://[^/\s:@]+:)[^@\s/]+@"), r"\g<pre>***@"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer ***"),
    (re.compile(r"\bbo_pat_[A-Za-z0-9_-]+"), "bo_pat_***"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), "sk-***"),
    # key=value、key: value、"key": "value"
    (
        re.compile(
            r"""(?ix)(?P<key>\b(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|authorization)\b
            ["']?\s*[:=]\s*["']?)(?P<val>[^\s"'&,;]+)"""
        ),
        r"\g<key>***",
    ),
    # Email：保留第一個字和網域
    (re.compile(r"\b([A-Za-z0-9])[A-Za-z0-9._%+-]*@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)\b"), r"\1***@\2"),
    # 台灣手機：0912-345-678、0912345678 → 0912-***-678
    (re.compile(r"\b(09\d{2})-?\d{3}-?(\d{3})\b"), r"\1-***-\2"),
]


def redact(text: str) -> str:
    for pattern, repl in _RULES:
        text = pattern.sub(repl, text)
    return text
