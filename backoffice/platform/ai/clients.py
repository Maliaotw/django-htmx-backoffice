"""LLMClient 介面與實作。程式只認這個介面；第 3 期把實作換成呼叫 ai-svc 的 RemoteLLMClient。

預設附一個「假模型」：用關鍵字規則回答，讓沒有金鑰的人也能跑 demo 和測試，而且不花錢。
它是刻意做得不完美的基準線，準確率報表量出來的就是它真實的表現。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from .schemas import TicketClassification, TicketClassificationInput


@dataclass
class Completion:
    data: dict
    input_tokens: int
    output_tokens: int
    cost_usd: float
    model: str
    provider: str


class LLMClient(Protocol):
    provider: str
    model: str

    def classify_ticket(self, data: TicketClassificationInput) -> Completion: ...


# 子原因：(鍵, 中文, 關鍵字)。越前面越具體，先比對到的分數加權較高。
SUB_REASONS: list[tuple[str, str, tuple[str, ...]]] = [
    (
        "damaged",
        "運送破損",
        (
            "破損",
            "壓壞",
            "壓扁",
            "壓凹",
            "撞凹",
            "撞傷",
            "凹陷",
            "摔破",
            "摔壞",
            "碎",
            "破了",
            "破成",
            "外盒",
            "箱子",
            "紙箱",
            "濕掉",
            "濕的",
            "運送",
            "寄來",
            "物流",
            "用丟的",
        ),
    ),
    (
        "wrong_item",
        "寄錯商品",
        (
            "寄錯",
            "送錯",
            "拿錯",
            "不是我訂",
            "不是我買",
            "收到的是",
            "收到的卻是",
            "錯的顏色",
            "顏色錯",
            "寄成",
            "訂單明明",
            "跟訂單",
            "別人的",
            "收到黑色",
            "收到灰色",
            "收到的標籤",
        ),
    ),
    (
        "missing",
        "少件",
        (
            "少了",
            "少一",
            "缺",
            "沒附",
            "漏寄",
            "只收到",
            "沒有附",
            "少寄",
            "只有兩",
            "只來一",
            "沒看到",
            "贈品沒",
            "沒收到贈",
        ),
    ),
    (
        "defect",
        "瑕疵／故障",
        (
            "壞",
            "故障",
            "不能充",
            "充不進",
            "沒反應",
            "瑕疵",
            "脫線",
            "破洞",
            "雜音",
            "破音",
            "沒聲音",
            "斷",
            "過熱",
            "冒煙",
            "發燙",
            "燙到",
            "鼓起",
            "失靈",
            "接觸不良",
            "掉漆",
            "裂",
            "污漬",
            "脫落",
            "剝落",
            "褪色",
            "鬆掉",
            "滑牙",
            "漏水",
            "滲水",
            "卡住",
            "變形",
            "掉毛",
            "化學味",
            "很快沒電",
            "凸起",
            "掉了",
        ),
    ),
    (
        "size",
        "尺寸不合",
        (
            "尺寸",
            "太小",
            "太大",
            "太緊",
            "太鬆",
            "太長",
            "太短",
            "太寬",
            "大一號",
            "小一號",
            "號",
            "腰圍",
            "褲長",
            "袖長",
            "版型",
            "腰",
            "雙人加大",
            "穿起來",
            "偏大",
            "偏小",
        ),
    ),
    (
        "not_as_described",
        "與描述不符",
        (
            "色差",
            "跟圖片",
            "跟照片",
            "照片",
            "圖片",
            "描述",
            "跟網頁",
            "網頁",
            "頁面說",
            "商品頁",
            "材質",
            "跟介紹",
            "說明寫",
            "說是",
            "標",
            "修圖",
            "實品",
            "不符",
            "規格是",
            "灌水",
            "寫天絲",
            "說防",
        ),
    ),
    (
        "changed_mind",
        "不想要了",
        (
            "不想要",
            "不喜歡",
            "鑑賞期",
            "衝動",
            "用不到",
            "買錯",
            "反悔",
            "改變心意",
            "重複",
            "不需要",
            "已經有",
            "更便宜",
            "不習慣",
            "不適合",
            "七天內",
            "沒拆",
            "還沒用",
            "冷靜",
        ),
    ),
    (
        "late",
        "配送延遲",
        (
            "還沒收到",
            "遲遲",
            "延遲",
            "等很久",
            "等好久",
            "怎麼還沒",
            "幾天了",
            "還沒到",
            "沒送到",
            "沒來",
            "還在路上",
            "卡五天",
            "沒更新",
            "還要多久",
            "第五天",
            "比較慢",
            "慢很多",
            "沒到",
            "到底什麼時候",
            "要等十天",
            "第三次",
        ),
    ),
    (
        "service",
        "服務態度",
        (
            "態度",
            "不回",
            "沒人回",
            "沒人接",
            "敷衍",
            "不理",
            "沒回覆",
            "很兇",
            "制式",
            "掛斷",
            "推銷",
            "回信要",
            "回覆速度",
            "回覆時間",
            "說法不同",
            "回電",
            "沒下文",
            "踢皮球",
            "亂放",
            "收件人員",
            "配送人員",
            "客服人員",
        ),
    ),
    (
        "payment",
        "付款與發票",
        (
            "發票",
            "刷卡",
            "扣款",
            "退款金額",
            "付款",
            "扣了",
            "重複扣",
            "統編",
            "退費",
            "折價券",
            "帳單",
            "退款多久",
            "報帳",
        ),
    ),
    (
        "usage",
        "使用詢問",
        (
            "怎麼用",
            "如何",
            "保養",
            "相容",
            "支援",
            "可以用在",
            "清洗",
            "洗衣機",
            "能不能",
            "適用",
            "可以裝",
            "可以微波",
            "可以泡",
            "能帶上",
            "能放",
            "能傳",
            "要先洗",
            "怎麼洗",
            "怎麼收納",
            "要配多少",
            "幾瓦",
            "能充",
            "連不上",
            "連手機",
            "哪一邊",
            "調整的方法",
            "還能用",
        ),
    ),
    (
        "order_status",
        "訂單進度",
        (
            "出貨了嗎",
            "什麼時候出貨",
            "改地址",
            "地址",
            "取消",
            "訂單進度",
            "何時出貨",
            "還沒出貨",
            "修改訂單",
            "物流單號",
            "單號",
            "改成超商",
            "合併",
            "加購",
            "處理中",
            "收得到",
            "收件人",
            "指定晚上",
            "到店",
            "確認信",
            "先寄",
            "在哪裡",
            "什麼時候會送到",
            "能到嗎",
            "改尺寸",
        ),
    ),
]
SUB_REASON_LABELS = {k: label for k, label, _ in SUB_REASONS} | {"other": "其他"}

COMPLAINT_CUES = ("生氣", "誇張", "失望", "爛", "投訴", "抱怨", "不能接受", "很差", "傻眼", "離譜", "氣死")
EXCHANGE_CUES = ("換貨", "換成", "換一", "換大", "換小", "更換", "換新", "換別")
RETURN_CUES = ("退貨", "退掉", "退回", "退錢", "要退", "想退")
QUESTION_CUES = ("請問", "想問", "嗎", "？", "?", "如何", "怎麼")
URGENT_CUES = ("冒煙", "過熱", "燒焦", "火花", "鼓起", "明天", "後天", "出國", "最後一天", "急")
HIGH_CUES = (
    "生氣",
    "誇張",
    "爛",
    "破損",
    "壞掉",
    "第二次",
    "再次",
    "一直",
    "好幾次",
    "立刻",
    "馬上",
    "失望",
    "離譜",
)
LOW_SUBS = {"usage", "order_status"}

DEPT_FOR_TYPE = {"return": "cs-1", "exchange": "cs-1", "complaint": "cs-2", "inquiry": "cs-2"}
INQUIRY_SUBS = {"usage", "order_status", "payment"}
COMPLAINT_SUBS = {"service", "late"}


def _count(text: str, cues) -> int:
    return sum(1 for c in cues if c in text)


class FakeLLMClient:
    provider = "fake"
    model = "fake-rules-v1"

    def classify_ticket(self, data: TicketClassificationInput) -> Completion:
        text = f"{data.subject}\n{data.body}"
        # 子原因：計分，取最高；並列時取清單裡較前面的
        scores = []
        for i, (key, _label, cues) in enumerate(SUB_REASONS):
            hits = _count(text, cues)
            if hits:
                scores.append((hits, -i, key))
        scores.sort(reverse=True)
        sub_reason = scores[0][2] if scores else "other"
        signals = len(scores)

        # 類型：關鍵字分數加上顧客自己選的類型當參考
        type_scores = {
            "exchange": _count(text, EXCHANGE_CUES) * 2,
            "return": _count(text, RETURN_CUES) * 2,
            "complaint": _count(text, COMPLAINT_CUES) * 2,
            "inquiry": _count(text, QUESTION_CUES),
        }
        if sub_reason in COMPLAINT_SUBS:
            type_scores["complaint"] += 2
        if sub_reason in INQUIRY_SUBS:
            type_scores["inquiry"] += 2
        if sub_reason in {"size", "wrong_item"}:
            type_scores["exchange"] += 1
        if sub_reason in {"changed_mind", "not_as_described", "damaged"}:
            type_scores["return"] += 1
        if data.customer_type:
            type_scores[data.customer_type] += 2
        ranked = sorted(type_scores.items(), key=lambda kv: kv[1], reverse=True)
        ticket_type = ranked[0][0] if ranked[0][1] > 0 else (data.customer_type or "inquiry")
        margin = ranked[0][1] - ranked[1][1]

        # 急迫度
        if _count(text, URGENT_CUES):
            priority = 4
        elif _count(text, HIGH_CUES) or sub_reason in {"damaged", "defect"} or ticket_type == "complaint":
            priority = 3
        elif ticket_type == "inquiry":
            priority = 1
        else:
            priority = 2

        department = DEPT_FOR_TYPE[ticket_type]
        if data.departments and department not in data.departments:
            department = next(iter(data.departments))

        confidence = 0.45 + 0.12 * min(signals, 3) + 0.06 * min(margin, 3)
        if sub_reason == "other":
            confidence -= 0.15
        confidence = round(max(0.2, min(0.97, confidence)), 2)

        reasons = []
        if sub_reason != "other":
            reasons.append(f"內容提到「{SUB_REASON_LABELS[sub_reason]}」相關字眼")
        if priority >= 3:
            reasons.append("語氣急或有安全疑慮" if priority == 4 else "顧客情緒較強或商品損壞")
        if data.customer_type and data.customer_type != ticket_type:
            reasons.append("內容和顧客選的類型不一致")
        result = TicketClassification(
            type=ticket_type,
            sub_reason=sub_reason,
            priority=priority,
            department_code=department,
            rationale=("；".join(reasons) or "沒有明顯關鍵字，依顧客選的類型判斷")[:300],
            confidence=confidence,
        )
        tokens_in = max(1, len(re.sub(r"\s", "", text)) // 2 + 80)
        return Completion(result.model_dump(), tokens_in, 60, 0.0, self.model, self.provider)


def get_client(provider: str) -> LLMClient:
    if provider == "fake":
        return FakeLLMClient()
    raise ValueError(f"不支援的 AI 供應商：{provider}")
