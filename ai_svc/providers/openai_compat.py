"""真模型：OpenAI 相容的 Chat Completions API，用「訪客自己的金鑰」呼叫。

只接受下面幾個預設的供應商網址，不讓人填任意網址：
金鑰和請求都只會送到這幾家，ai-svc 也不會被拿去打內網（SSRF）。
金鑰每次由 Django 從訪客自己的 session 取出、跟著請求送進來，ai-svc 不存、不寫 log。
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass

import httpx

from ai_contracts import (
    Completion,
    ReplyDelta,
    ReplyDone,
    ReplyDraftInput,
    ReportQueryInput,
    TicketClassificationInput,
)


@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    base_url: str
    models: tuple[str, ...]  # 建議的模型名稱；供應商會改名，所以也接受自己填
    signup: str  # 去哪裡申請金鑰（給畫面顯示）

    @property
    def name(self) -> str:
        """供應商本身的名字（label 去掉括號說明），例如 OpenRouter。"""
        return self.label.split("（")[0]


PRESETS: dict[str, Preset] = {
    p.key: p
    for p in (
        Preset(
            "gemini",
            "Google Gemini（AI Studio，有免費額度）",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            ("gemini-2.5-flash", "gemini-2.0-flash"),
            "https://aistudio.google.com/apikey",
        ),
        Preset(
            "groq",
            "Groq（有免費額度）",
            "https://api.groq.com/openai/v1",
            ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"),
            "https://console.groq.com/keys",
        ),
        Preset(
            "openrouter",
            "OpenRouter（有免費模型）",
            "https://openrouter.ai/api/v1",
            ("meta-llama/llama-3.3-70b-instruct:free",),
            "https://openrouter.ai/keys",
        ),
        Preset(
            "openai",
            "OpenAI（付費）",
            "https://api.openai.com/v1",
            ("gpt-4o-mini",),
            "https://platform.openai.com/api-keys",
        ),
    )
}
MODEL_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,80}$")
TIMEOUT = httpx.Timeout(20.0, connect=5.0)
DEFAULT_TRANSPORT: httpx.BaseTransport | None = None  # 測試時換成假的供應商


class ProviderError(Exception):
    def __init__(self, message: str, *, status: int | None = None, retryable: bool = True):
        super().__init__(message)
        self.status, self.retryable = status, retryable


def validate(preset: str, model: str, key: str) -> Preset:
    """檢查三個欄位；不合格丟 ValueError（訊息可以直接給使用者看，不含金鑰）。"""
    if preset not in PRESETS:
        raise ValueError("不支援的供應商")
    if not MODEL_RE.match(model or ""):
        raise ValueError("模型名稱只能有英數字和 . _ : / -")
    if not key or len(key) > 300 or any(c.isspace() for c in key):
        raise ValueError("金鑰格式不對")
    return PRESETS[preset]


def _error(resp: httpx.Response) -> ProviderError:
    if resp.status_code in (401, 403):
        return ProviderError("金鑰無效或沒有這個模型的權限", status=resp.status_code, retryable=False)
    if resp.status_code == 404:
        return ProviderError("供應商找不到這個模型", status=404, retryable=False)
    if resp.status_code == 429:
        return ProviderError("供應商的額度或速率限制用完了", status=429, retryable=False)
    return ProviderError(
        f"供應商回 {resp.status_code}", status=resp.status_code, retryable=resp.status_code >= 500
    )


CLASSIFY_PROMPT = """你是電商客服的工單分類助手。只回一個 JSON 物件，不要其他文字。欄位：
type: return | exchange | complaint | inquiry
sub_reason: size | defect | wrong_item | damaged | missing | not_as_described | changed_mind
  | late | service | payment | usage | order_status | other
priority: 1 到 4 的整數（4 最急：安全疑慮或非常生氣）
department_code: 從 departments 的代碼裡挑一個
rationale: 繁體中文，60 字以內，說明判斷依據
confidence: 0 到 1 的小數"""

REPORT_PROMPT = """你是報表助手。使用者用中文問問題，你只能從 reports 清單裡挑一份最符合的報表，
並從各參數的 choices 選值。只回一個 JSON 物件：
report_key（清單裡的 key，答不出來時是 null）、params（參數名 → 值）、
rationale（繁體中文 60 字以內）、confidence（0 到 1）、alternatives（最多 3 個其他 key）。
不要編造清單外的 key。"""

REPLY_PROMPT = """你是「晴木選物」的客服人員，替同事寫一封給顧客的回覆草稿。
用繁體中文、口吻親切有禮、150 字以內。先道歉或致謝，再說明下一步；
不要承諾具體的退款金額或日期，那些由同事確認。最後一行署名。只輸出信件內容。"""


class OpenAICompatClient:
    def __init__(
        self, preset: str, model: str, api_key: str, *, transport: httpx.BaseTransport | None = None
    ):
        self.preset = validate(preset, model, api_key)
        self.provider = f"byo:{preset}"
        self.model = model
        self._key = api_key
        self._transport = transport or DEFAULT_TRANSPORT

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.preset.base_url,
            timeout=TIMEOUT,
            transport=self._transport,
            headers={"Authorization": f"Bearer {self._key}"},
        )

    def _json(self, system: str, payload: dict) -> Completion:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.2,
        }
        try:
            with self._client() as http:
                resp = http.post("/chat/completions", json=body)
        except httpx.TransportError as exc:
            raise ProviderError(f"連不上供應商：{type(exc).__name__}") from None
        if resp.status_code >= 400:
            raise _error(resp)
        out = resp.json()
        text = out["choices"][0]["message"]["content"] or ""
        try:
            data = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip()))
        except json.JSONDecodeError:
            data = {"_raw": text[:500]}  # 交給 gateway 的 schema 驗證判成「輸出不合格式」
        usage = out.get("usage") or {}
        return Completion(
            data=data if isinstance(data, dict) else {"_raw": str(data)[:500]},
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            cost_usd=0.0,  # 自備金鑰：花的是訪客自己的額度，我們不估價
            model=self.model,
            provider=self.provider,
        )

    def classify_ticket(self, data: TicketClassificationInput) -> Completion:
        return self._json(CLASSIFY_PROMPT, data.model_dump(exclude={"provider"}))

    def plan_report_query(self, data: ReportQueryInput) -> Completion:
        return self._json(REPORT_PROMPT, data.model_dump(exclude={"provider"}))

    def stream_reply_draft(self, data: ReplyDraftInput) -> Iterator[ReplyDelta | ReplyDone]:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": REPLY_PROMPT},
                {
                    "role": "user",
                    "content": json.dumps(data.model_dump(exclude={"provider"}), ensure_ascii=False),
                },
            ],
            "stream": True,
            "temperature": 0.5,
        }
        parts: list[str] = []
        usage: dict = {}
        try:
            with self._client() as http, http.stream("POST", "/chat/completions", json=body) as resp:
                if resp.status_code >= 400:
                    resp.read()
                    raise _error(resp)
                for line in resp.iter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    chunk = json.loads(line[6:])
                    usage = chunk.get("usage") or usage
                    for choice in chunk.get("choices") or []:
                        text = (choice.get("delta") or {}).get("content")
                        if text:
                            parts.append(text)
                            yield ReplyDelta(text=text)
        except httpx.TransportError as exc:
            raise ProviderError(f"連不上供應商：{type(exc).__name__}") from None
        full = "".join(parts)
        yield ReplyDone(
            text=full,
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or len(full) // 2),
            cost_usd=0.0,
            model=self.model,
            provider=self.provider,
        )
