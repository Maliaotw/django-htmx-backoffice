"""用中文問報表：Django 把「這個人看得到的報表」清單交給模型，模型回選哪一份、參數是什麼。

模型只拿得到清單上的報表和參數選項，不碰資料；真正執行報表還是 Django，走跟人手動打開報表同一條路。
"""

from pydantic import BaseModel, Field


class ParamSpec(BaseModel):
    name: str
    label: str
    choices: list[tuple[str, str]] = Field(default_factory=list, description="(值, 中文)")
    default: str = ""


class ReportSpec(BaseModel):
    key: str
    title: str
    group: str
    description: str = ""
    params: list[ParamSpec] = Field(default_factory=list)


class ReportQueryInput(BaseModel):
    provider: str = "fake"
    question: str = Field(min_length=1, max_length=300)
    today: str = Field(description="使用者的今天（YYYY-MM-DD），讓模型解讀「上個月」")
    reports: list[ReportSpec] = Field(description="這個人有權限看的報表；空的代表一份都沒有")


class ReportQueryPlan(BaseModel):
    report_key: str | None = Field(None, description="選了哪份報表；答不出來時是 null")
    params: dict[str, str] = Field(default_factory=dict)
    rationale: str = Field("", max_length=200)
    confidence: float = Field(0, ge=0, le=1)
    alternatives: list[str] = Field(default_factory=list, max_length=3, description="最接近的其他報表 key")
