"""假模型：用關鍵字規則回答，讓沒有金鑰的人也能跑 demo 和測試，而且不花錢。

它是刻意做得不完美的基準線，準確率報表量出來的就是它真實的表現。
規則在 ai-svc 裡；Django 灌示範資料時會在同一個程序裡直接用它批次產生歷史建議（不經過 HTTP）。
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from ai_contracts import (
    Completion,
    ReplyDelta,
    ReplyDone,
    ReplyDraftInput,
    ReportQueryInput,
    ReportQueryPlan,
    TicketClassification,
    TicketClassificationInput,
)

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
        return Completion(
            data=result.model_dump(),
            input_tokens=tokens_in,
            output_tokens=60,
            cost_usd=0.0,
            model=self.model,
            provider=self.provider,
        )

    def stream_reply_draft(self, data: ReplyDraftInput) -> Iterator[ReplyDelta | ReplyDone]:
        from .fake_reply import stream

        return stream(data, model=self.model, provider=self.provider)

    def plan_report_query(self, data: ReportQueryInput) -> Completion:
        plan = plan_report_query(data)
        catalog = sum(len(r.title) + len(r.description) for r in data.reports)
        return Completion(
            data=plan.model_dump(),
            input_tokens=max(1, (len(data.question) + catalog) // 2 + 120),
            output_tokens=40,
            cost_usd=0.0,
            model=self.model,
            provider=self.provider,
        )


# ── 用中文問報表 ─────────────────────────────────────
# 主題：(問題裡的字眼, 報表標題或說明裡的字眼)。只拿使用者看得到的報表比對，不知道有哪些報表 key。
REPORT_TOPICS: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("營收", "業績", "賣了多少", "銷售額", "收入", "生意", "營業額"), ("營收",)),
    (("品類", "分類", "類別", "哪一類", "哪類", "賣最好", "熱銷", "排行", "暢銷"), ("品類", "排行")),
    (("代客", "專屬價", "業務下單", "幫客人下單"), ("代客",)),
    (("退貨", "換貨", "退換", "原因", "為什麼退"), ("退換貨", "原因")),
    (("回覆", "時效", "SLA", "sla", "逾時", "多久回", "結案"), ("SLA", "回覆")),
    (("退款", "退錢", "退了多少錢"), ("退款",)),
    (("缺貨", "低庫存", "安全庫存", "補貨", "快沒了", "不夠賣"), ("安全庫存",)),
    (("庫存", "異動", "進貨", "盤點", "存貨"), ("庫存", "異動")),
    (("會員", "等級", "金卡", "銀卡", "VIP", "vip"), ("會員等級",)),
    (("分群", "名單", "流失", "喚回", "沉睡", "冠軍", "RFM", "rfm", "回購"), ("分群",)),
]
# 期間參數（name 是 days）的說法，越長的放越前面
PERIOD_CUES: list[tuple[tuple[str, ...], str]] = [
    (("上個月", "上月", "前一個月"), "last_month"),
    (("本月", "這個月", "這月", "當月"), "this_month"),
    (("三個月", "90 天", "90天", "一季", "這季"), "90"),
    (("這週", "本週", "這禮拜", "一週", "七天", "7 天", "7天", "最近幾天"), "7"),
    (("一個月", "30 天", "30天", "近一月"), "30"),
]


def _report_scores(question: str, reports) -> list[tuple[int, int, object, list[str]]]:
    scored = []
    for order, spec in enumerate(reports):
        text = f"{spec.title} {spec.description}"
        score, hits = 0, []
        for cues, targets in REPORT_TOPICS:
            found = [c for c in cues if c in question]
            if found and any(t in text for t in targets):
                score += len(found)
                hits += found
        # 標題裡的兩字詞直接出現在問題裡也算；但跨在兩個已命中詞中間的不算
        # （「退貨原因」裡的「貨原」不是一個詞）
        covered = set()
        for h in hits:
            start = question.find(h)
            while start != -1:
                covered.update(range(start, start + len(h)))
                start = question.find(h, start + 1)
        title = spec.title.replace(" ", "")
        for i in range(len(title) - 1):
            pair = title[i : i + 2]
            at = question.find(pair)
            if at == -1 or any(pair in h or h in pair for h in hits):
                continue
            if {at, at + 1} <= covered:
                continue
            score += 1
            hits.append(pair)
        scored.append((score, -order, spec, hits))
    scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
    return scored


def _pick_params(question: str, spec) -> tuple[dict[str, str], list[str]]:
    params, notes = {}, []
    for p in spec.params:
        if p.name == "days":
            for cues, value in PERIOD_CUES:
                hit = next((c for c in cues if c in question), None)
                if hit and value in {v for v, _ in p.choices}:
                    params[p.name] = value
                    notes.append(f"期間依「{hit}」")
                    break
            continue
        # 「只看退貨」「只看換貨」：問題只提到其中一個時選它
        only = {v: label.removeprefix("只看") for v, label in p.choices if label.startswith("只看")}
        mentioned = [v for v, word in only.items() if word in question]
        if len(mentioned) == 1:
            params[p.name] = mentioned[0]
            notes.append(f"{p.label}依「{only[mentioned[0]]}」")
            continue
        for value, label in p.choices:
            if label and label not in ("全部", p.label) and label in question:
                params[p.name] = value
                notes.append(f"{p.label}依「{label}」")
                break
    return params, notes


def plan_report_query(data: ReportQueryInput) -> ReportQueryPlan:
    question = data.question
    if not data.reports:
        return ReportQueryPlan(rationale="你目前沒有可以看的報表", confidence=0.9)
    scored = _report_scores(question, data.reports)
    best_score, _, best, hits = scored[0]
    if best_score == 0:
        return ReportQueryPlan(rationale="你看得到的報表裡，沒有和這個問題相關的", confidence=0.3)
    params, notes = _pick_params(question, best)
    words = "、".join(f"「{h}」" for h in hits[:3])
    rationale = f"問題提到{words}，最接近「{best.title}」" + (f"；{'，'.join(notes)}" if notes else "")
    alternatives = [s[2].key for s in scored[1:3] if s[0] > 0]
    confidence = round(min(0.95, 0.45 + 0.12 * best_score), 2)
    return ReportQueryPlan(
        report_key=best.key,
        params=params,
        rationale=rationale[:200],
        confidence=confidence,
        alternatives=alternatives,
    )
