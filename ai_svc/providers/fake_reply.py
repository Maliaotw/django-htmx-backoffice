"""假模型的客服回覆草稿：依工單類型與子原因套範本，再切成小段一段一段送，模擬真模型的串流。

刻意寫得像真的客服信（道歉、下一步、署名），但不承諾退款金額或日期：那些要客服自己確認。
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Iterator

from ai_contracts import ReplyDelta, ReplyDone, ReplyDraftInput

ISSUE = {
    "damaged": "商品在運送途中破損",
    "defect": "商品有瑕疵",
    "wrong_item": "收到的商品和訂購的不一樣",
    "missing": "包裹裡少了商品",
    "size": "尺寸或容量不合適",
    "not_as_described": "商品和網頁描述有落差",
    "changed_mind": "想退回商品",
    "late": "包裹遲遲沒有收到",
    "service": "這次的服務讓您不愉快",
    "payment": "付款上的問題",
    "usage": "商品使用上的疑問",
    "order_status": "訂單目前的進度",
}
NEXT_STEP = {
    "damaged": "麻煩您拍下商品和外箱的照片回覆給我們，確認後我們會安排免費寄回換新，運費由我們負擔。",
    "defect": "麻煩您拍下瑕疵的位置回覆給我們，確認後會依您的意願安排換新或退貨。",
    "wrong_item": "我們會先寄出正確的商品，同時安排物流到府收回寄錯的那一件，您不用另外付運費。",
    "missing": "我們正在和倉庫核對出貨紀錄，確認後會盡快把少的商品補寄給您。",
    "size": "如果商品還沒拆封使用，可以幫您換成其他尺寸或容量，請告訴我們想換成哪一款。",
    "not_as_described": "想請您再描述一下和網頁不同的地方，我們會一起確認，也可以安排退貨。",
    "changed_mind": "商品在到貨 7 天內、保持完整包裝都可以申請退貨，我們會寄送退貨說明給您。",
    "late": "我們已經向物流查詢包裹位置，有進一步消息會第一時間通知您。",
    "service": "我們會把您的意見轉給負責的同事檢討，也想了解還有哪裡可以幫您補救。",
    "payment": "我們會先核對這筆款項，確認後回覆您處理方式。",
    "usage": "以下是使用上的建議，如果還是不順，歡迎再告訴我們您遇到的狀況。",
    "order_status": "我們會幫您確認訂單的出貨進度，稍後回覆您預計到貨的時間。",
}
TYPE_FALLBACK = {
    "return": "我們會協助您辦理退貨，稍後會寄送退貨流程說明。",
    "exchange": "我們會協助您辦理換貨，請告訴我們想換成哪一款。",
    "complaint": "我們會認真檢討這次的狀況，並盡快給您處理方式。",
    "inquiry": "我們會確認後盡快回覆您。",
}


def compose(data: ReplyDraftInput) -> str:
    key = data.sub_reason or ""
    issue = ISSUE.get(key, "這次的狀況")
    lines = [f"您好，謝謝您告訴我們{issue}，造成您的不便真的很抱歉。"]
    last_customer = next((t for t in reversed(data.conversation) if t.role == "customer"), None)
    if last_customer is not None and data.conversation and data.conversation[-1].role == "customer":
        lines.append("也收到您後來補充的說明，謝謝您。")
    lines.append(
        NEXT_STEP.get(key) or TYPE_FALLBACK.get(data.ticket_type or "inquiry", TYPE_FALLBACK["inquiry"])
    )
    if data.order_summary:
        lines.append(f"（相關訂單：{data.order_summary}）")
    lines.append("有任何問題都可以直接回覆這則訊息。")
    return "\n".join(lines[:-1]) + "\n\n" + lines[-1] + f"\n\n{data.staff_name or '晴木選物客服'}"


def chunks(text: str) -> Iterator[str]:
    """切成 1–4 個字一段，標點和換行自己一段，看起來像模型一個 token 一個 token 吐。"""
    yield from re.findall(r"\n+|[，。、！？（）：；]|[^\n，。、！？（）：；]{1,3}", text)


def delay_seconds() -> float:
    return max(0.0, float(os.environ.get("AI_FAKE_STREAM_DELAY_MS", "25"))) / 1000


def stream(data: ReplyDraftInput, *, model: str, provider: str) -> Iterator[ReplyDelta | ReplyDone]:
    text = compose(data)
    pause = delay_seconds()
    for piece in chunks(text):
        if pause:
            time.sleep(pause)
        yield ReplyDelta(text=piece)
    prompt = data.subject + data.body + "".join(t.text for t in data.conversation)
    yield ReplyDone(
        text=text,
        input_tokens=max(1, len(re.sub(r"\s", "", prompt)) // 2 + 120),
        output_tokens=max(1, len(text) // 2),
        cost_usd=0.0,
        model=model,
        provider=provider,
    )
