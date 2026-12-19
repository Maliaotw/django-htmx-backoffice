"""個資遮罩：沒有 customers.pii.view 時電話、Email、地址只顯示部分；送進 AI 前也用這裡。"""

import re

# 分隔可以是 - 空白 或 .；開頭可以是 0 或 +886（國碼後面的 0 可有可無）；區碼可以加括號
_SEP = r"[-\s.]?"
PHONE_RE = re.compile(rf"(?<!\d)(?:\+?886{_SEP}0?|0)9\d{{2}}{_SEP}\d{{3}}{_SEP}\d{{3}}(?!\d)")
LANDLINE_RE = re.compile(rf"(?<!\d)(?:\+?886{_SEP}\(?0?|\(?0)\d{{1,2}}\)?{_SEP}\d{{3,4}}{_SEP}\d{{4}}(?!\d)")
EMAIL_RE = re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) < 7:
        return "•••" if digits else ""
    return f"{digits[:4]}-•••-{digits[-3:]}"


def mask_email(email: str) -> str:
    if not email or "@" not in email:
        return email or ""
    local, domain = email.split("@", 1)
    return f"{local[:1]}•••@{domain}"


def mask_address(address: str) -> str:
    if not address:
        return ""
    return address[:6] + "•••"


def scrub_text(text: str) -> str:
    """把自由文字裡的電話和 Email 換成記號（送 AI 前用）。"""
    text = PHONE_RE.sub("[電話]", text or "")
    text = LANDLINE_RE.sub("[電話]", text)
    return EMAIL_RE.sub("[Email]", text)
