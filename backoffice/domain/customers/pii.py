"""個資遮罩：實作在 foundation.core.pii（AI 閘道送資料前也要用）。"""

from backoffice.foundation.core.pii import mask_address, mask_email, mask_phone, scrub_text

__all__ = ["mask_address", "mask_email", "mask_phone", "scrub_text"]
