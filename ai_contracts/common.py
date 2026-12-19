from pydantic import BaseModel, Field


class Completion(BaseModel):
    """ai-svc 每個端點的回應外殼：結果放 data，其他是計費與紀錄用的欄位。"""

    data: dict
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: float = Field(ge=0)
    model: str
    provider: str


class ErrorBody(BaseModel):
    detail: str
