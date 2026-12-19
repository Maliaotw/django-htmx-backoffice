"""用中文問報表。

流程：把「這個人看得到的報表」與各報表的參數選項交給 AI → AI 回選哪份與參數 → 這裡再驗一次
（報表要在清單上、參數要是可選的值）→ 存成 ReportQuery，畫面先顯示「我會執行『…』，參數…」，
按執行才跑 reports.run()，和手動打開報表同一條路、同一套權限與資料範圍。
"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from backoffice.foundation.accounts.permissions import authorize
from backoffice.foundation.core.exceptions import DomainError
from backoffice.foundation.core.ids import next_number
from backoffice.platform.ai import gateway
from backoffice.platform.ai.models import AICall
from backoffice.platform.ai.schemas import ParamSpec, ReportQueryInput, ReportSpec
from backoffice.platform.sysconfig.services import get as setting

from . import reports
from .models import ReportQuery
from .reports import InvalidParams

MAX_QUESTION = 300


def catalog(user) -> list[ReportSpec]:
    """只放這個人有權限的報表；動態選項（例如倉庫）也照這個人能選的給。"""
    return [
        ReportSpec(
            key=d.key,
            title=d.title,
            group=d.group,
            description=d.description,
            params=[
                ParamSpec(name=p.name, label=p.label, choices=p.options(user), default=p.default)
                for p in d.params
            ],
        )
        for d in reports.available(user)
    ]


def _clean_params(user, definition, proposed: dict) -> tuple[dict, list[str]]:
    params, dropped = {}, []
    known = {p.name: p for p in definition.params}
    for name, value in (proposed or {}).items():
        p = known.get(name)
        if p is None:
            dropped.append(name)
            continue
        try:
            params[name] = p.clean(user, value)
        except InvalidParams:
            dropped.append(p.label)
    for p in definition.params:  # 沒給的用預設值，和手動打開報表一樣
        params.setdefault(p.name, p.default)
    return params, dropped


def asked_today(user) -> int:
    start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    return ReportQuery.objects.filter(user=user, created_at__gte=start).count()


def ask(user, question: str) -> ReportQuery:
    authorize(user, "dataio.report.view")
    authorize(user, "ai.report_query.run")  # 會呼叫 AI；唯讀權杖（*.view）不能觸發
    question = " ".join((question or "").split())
    if not question:
        raise DomainError("請輸入想問的問題")
    if len(question) > MAX_QUESTION:
        raise DomainError(f"問題最多 {MAX_QUESTION} 字")
    if asked_today(user) >= setting("dataio.ask_daily_limit"):
        raise DomainError("今天的提問次數已經用完，明天再試，或直接從下面的清單打開報表")
    available = {d.key: d for d in reports.available(user)}
    with transaction.atomic():
        number = next_number("RQ")
    query = ReportQuery(number=number, user=user, question=question)
    data = ReportQueryInput(question=question, today=timezone.localdate().isoformat(), reports=catalog(user))
    try:
        result = gateway.plan_report_query(data, target_id=number)
    except gateway.AIUnavailable as exc:
        query.status, query.error = ReportQuery.Status.UNAVAILABLE, str(exc)[:300]
        query.save()
        return query
    query.ai_call_id = result.call.pk
    plan = result.plan
    if plan is None:
        query.status = ReportQuery.Status.FAILED
        query.error = "AI 的回覆不合格式，請換個說法或直接打開報表"
        query.save()
        return query
    query.rationale, query.confidence = plan.rationale[:200], plan.confidence
    query.alternatives = [k for k in plan.alternatives if k in available and k != plan.report_key][:3]
    if plan.report_key is None:
        query.status = ReportQuery.Status.UNANSWERABLE
    elif plan.report_key not in available:
        # 模型選了清單外的報表（不存在或沒權限）：不執行，記成輸出不合格
        query.status = ReportQuery.Status.REJECTED
        query.error = "AI 選了你不能看的報表，已經擋下"
        AICall.objects.filter(pk=result.call.pk).update(
            status=AICall.Status.INVALID, error=f"選了清單外的報表：{plan.report_key}"[:2000]
        )
    else:
        definition = available[plan.report_key]
        query.status = ReportQuery.Status.PLANNED
        query.report_key = definition.key
        query.params, query.dropped = _clean_params(user, definition, plan.params)
    query.save()
    return query


def get(user, number: str) -> ReportQuery:
    from django.http import Http404

    query = ReportQuery.objects.filter(number=number, user=user).first()
    if query is None:
        raise Http404
    return query


def find(user, number: str) -> ReportQuery | None:
    if not number:
        return None
    return ReportQuery.objects.filter(number=number, user=user).first()


def mark_executed(user, query: ReportQuery) -> None:
    """畫面按「執行」：記下時間；畫面接著轉到報表頁，由報表頁照一般流程執行。"""
    if query.user_id != user.pk:
        from django.http import Http404

        raise Http404
    if query.status != ReportQuery.Status.PLANNED:
        raise DomainError("這個問題沒有可以執行的報表")
    if query.executed_at is None:
        query.executed_at = timezone.now()
        query.save(update_fields=["executed_at"])


def execute(user, query: ReportQuery):
    """跟手動打開報表同一條路：reports.run() 會再檢查一次權限與參數。"""
    if query.user_id != user.pk:
        from django.http import Http404

        raise Http404
    if query.status != ReportQuery.Status.PLANNED:
        raise DomainError("這個問題沒有可以執行的報表")
    definition, params, result = reports.run(user, query.report_key, query.params)
    if query.executed_at is None:
        query.executed_at = timezone.now()
        query.save(update_fields=["executed_at"])
    return definition, params, result


def describe(user, query: ReportQuery) -> dict:
    """畫面與 API 共用：條件籤、範圍註記、相近報表。"""
    info = {"definition": None, "chips": [], "scope_note": "", "alternatives": []}
    available = {d.key: d for d in reports.available(user)}
    if query.report_key in available:
        definition = available[query.report_key]
        info["definition"] = definition
        for p in definition.params:
            labels = dict(p.options(user))
            value = query.params.get(p.name, p.default)
            info["chips"].append((p.label, labels.get(value, value)))
        info["scope_note"] = reports.scope_note(user, definition)
    info["alternatives"] = [available[k] for k in query.alternatives if k in available]
    return info
