"""個資遮罩：沒有 customers.pii.view 時電話、Email、地址只顯示部分；送進 AI 前也用這裡。"""

import re

PHONE_RE = re.compile(r"(?<!\d)(09\d{2})[-\s]?(\d{3})[-\s]?(\d{3})(?!\d)")
LANDLINE_RE = re.compile(r"(?<!\d)(0\d{1,2})[-\s]?(\d{3,4})[-\s]?(\d{4})(?!\d)")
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
