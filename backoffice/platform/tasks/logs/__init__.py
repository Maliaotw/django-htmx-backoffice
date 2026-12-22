"""任務執行日誌：任務裡照常用 logging，就會記到「目前這個任務」底下。

分三層，各自只做一件事：

- 即時尾段（live.py）：執行中最新的幾百行放 Redis list，畫面每 2 秒輪詢，不打資料庫。
- 完整日誌（archive.py）：gzip 分段寫進 Django storage（別名 ``tasklogs``），
  本機是檔案，正式環境可換物件儲存。
- 摘要（TaskRun 的 log_* 欄位）：行數、大小、錯誤數、最後 200 行、分段清單；畫面預設只讀這裡。

collector.py 把這三層串起來：logging handler → 目前任務的 RunLog（contextvar）→ 批次寫出。
設計理由與取捨見 docs/architecture/task-logs.md 與 ADR 0010。
"""

from .collector import RunLog, current, install_handler, submit_in_context

__all__ = ["RunLog", "current", "install_handler", "submit_in_context"]
