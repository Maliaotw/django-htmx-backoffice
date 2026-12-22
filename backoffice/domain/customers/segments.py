"""RFM 分群：最近購買（R）、購買次數（F）、消費金額（M）各打 1–5 分，再依規則分群。

分數用「在所有有消費的客戶裡排第幾」換算（同值同分），所以分群會跟著資料分布走，不用手調門檻。
規則由上往下比對，第一條符合的就是這位客戶的分群；最後一條一定符合，每位有消費的客戶都會有分群。
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass


@dataclass(frozen=True)
class Segment:
    key: str
    label: str
    rule: str  # 給人看的條件
    meaning: str  # 這群人是誰
    action: str  # 建議怎麼做
    tone: str  # 徽章顏色：success、info、warning、error、primary（淡底）／加 -solid 實心／info-outline／neutral


SEGMENTS: tuple[Segment, ...] = (
    Segment(
        "champions",
        "冠軍客戶",
        "R≥4、F≥4、M≥4",
        "最近才買、常買、買得多，是最有價值的一群。",
        "優先服務；新品與活動先通知，可邀請試用。",
        "success-solid",
    ),
    Segment(
        "at_risk",
        "需喚回",
        "R≤2，而且 F≥3 或 M≥4",
        "以前常買或買得多，但已經一段時間沒回來。",
        "盡快聯繫；用專屬優惠或關懷電話把人找回來。",
        "error-solid",
    ),
    Segment(
        "loyal",
        "忠誠客戶",
        "R≥3、F≥4",
        "穩定回購的老客人。",
        "會員升級、回購提醒，維持關係。",
        "primary-soft",
    ),
    Segment(
        "new",
        "新客",
        "R≥4、F=1",
        "最近第一次下單。",
        "首購後關懷、教學內容，推第二張訂單。",
        "info",
    ),
    Segment(
        "potential",
        "潛力客戶",
        "R≥4、F 為 2–3",
        "最近有回購，還在培養習慣。",
        "推薦搭配商品、集點活動。",
        "info-outline",
    ),
    Segment(
        "need_attention",
        "需關注",
        "R=3、F≤3",
        "購買間隔開始拉長。",
        "提醒與限時優惠，避免掉進需喚回。",
        "warning",
    ),
    Segment(
        "hibernating",
        "沉睡客戶",
        "R≤2、F≤2、M≤3",
        "很久沒來、買得也不多。",
        "低成本的大量訊息即可，不必花人力。",
        "neutral",
    ),
)
BY_KEY = {s.key: s for s in SEGMENTS}
CHOICES = tuple((s.key, s.label) for s in SEGMENTS)


def get(key: str) -> Segment | None:
    return BY_KEY.get(key)


def label(key: str) -> str:
    seg = BY_KEY.get(key)
    return seg.label if seg else "尚未分群"


def classify(r: int, f: int, m: int) -> str:
    if r >= 4 and f >= 4 and m >= 4:
        return "champions"
    if r <= 2 and (f >= 3 or m >= 4):
        return "at_risk"
    if r >= 3 and f >= 4:
        return "loyal"
    if r >= 4 and f == 1:
        return "new"
    if r >= 4:
        return "potential"
    if r == 3:
        return "need_attention"
    return "hibernating"


def quantile_scorer(values: list[float]):
    """回傳 score(v)：v 在 values 裡的百分位（同值取中間名次），換成 1–5 分。越大分數越高。

    用中間名次，所以同值同分、而且大家都一樣（或只有一位客戶）時是中間的 3 分，不會全部掉到 1 分。
    """
    ordered = sorted(values)
    n = len(ordered)

    def score(v: float) -> int:
        if n == 0:
            return 3
        below = bisect_left(ordered, v)  # 嚴格小於 v 的個數
        same = bisect_right(ordered, v) - below
        return min(5, 1 + int((below + same / 2) * 5 // n))

    return score


@dataclass(frozen=True)
class Metrics:
    customer_id: object
    recency_days: int
    frequency: int
    monetary: float


@dataclass(frozen=True)
class Scored:
    metrics: Metrics
    r: int
    f: int
    m: int
    segment: str


def score_all(rows: list[Metrics]) -> list[Scored]:
    """R：天數越少越好，所以用負值排序。"""
    r_score = quantile_scorer([-x.recency_days for x in rows])
    f_score = quantile_scorer([x.frequency for x in rows])
    m_score = quantile_scorer([x.monetary for x in rows])
    out = []
    for x in rows:
        r, f, m = r_score(-x.recency_days), f_score(x.frequency), m_score(x.monetary)
        out.append(Scored(x, r, f, m, classify(r, f, m)))
    return out


def explain(recency_days: int | None, frequency: int, monetary, window_days: int) -> str:
    """分群說明：把數字轉成一句話，給業務看。"""
    if recency_days is None:
        return "這段期間沒有消費紀錄，還沒有分群。"
    when = "今天" if recency_days == 0 else f" {recency_days} 天前"
    months = max(1, round(window_days / 30))
    return f"最近一次下單是{when}，近 {months} 個月買了 {frequency} 次，共 NT${float(monetary):,.0f}。"
