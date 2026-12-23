"""報表、匯入、匯出。報表和匯入格式都從註冊表來，所以新增一張報表或一種格式，API 不用改。"""

from typing import cast

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from backoffice.foundation.core.exceptions import DomainError
from backoffice.platform.dataio import asks, imports, reports
from backoffice.platform.dataio import services as dataio
from backoffice.platform.dataio.models import ImportJob, ReportQuery
from backoffice.platform.dataio.reports import InvalidParams
from backoffice.platform.tasks.models import TaskRun

from .base import BaseViewSet, cleaned
from .platform import TaskOut


class ParamOut(serializers.Serializer):
    name = serializers.CharField()
    label = serializers.CharField()
    default = serializers.CharField()
    options = serializers.ListField(child=serializers.DictField(), help_text="[{value, label}]")


class ReportOut(serializers.Serializer):
    key = serializers.CharField()
    title = serializers.CharField()
    group = serializers.CharField()
    description = serializers.CharField()
    permission = serializers.CharField(source="perm")
    params = serializers.SerializerMethodField()

    def get_params(self, obj) -> list[dict]:
        user = self.context["request"].user
        return [
            {
                "name": p.name,
                "label": p.label,
                "default": p.default,
                "options": [{"value": v, "label": lbl} for v, lbl in p.options(user)],
            }
            for p in obj.params
        ]


class ReportResultOut(serializers.Serializer):
    key = serializers.CharField()
    title = serializers.CharField()
    params = serializers.DictField(child=serializers.CharField())
    columns = serializers.ListField(child=serializers.DictField(), help_text="[{key, label}]")
    rows = serializers.ListField(child=serializers.DictField())
    summary = serializers.ListField(child=serializers.DictField(), help_text="[{label, value}]")
    chart = serializers.DictField(allow_null=True, help_text="ECharts option，可直接丟給 echarts.setOption")


class ExportIn(serializers.Serializer):
    days = serializers.CharField(required=False, help_text="報表參數，同 GET /reports/{key}")
    warehouse = serializers.CharField(required=False)
    type = serializers.CharField(required=False)
    segment = serializers.CharField(required=False)


def _bad_params(exc):
    return serializers.ValidationError({"params": [str(exc)]})


class ReportViewSet(BaseViewSet):
    feature = "reports"
    lookup_url_kwarg = "report_key"
    lookup_value_regex = "[a-z_]+\\.[a-z_]+"
    required_perms = {
        "list": "dataio.report.view",
        "retrieve": "dataio.report.view",
        "runs": "dataio.export.run",
    }
    api_tag = "reports"

    @extend_schema(
        summary="我看得到的報表（依權限）與每張的參數",
        responses=ReportOut(many=True),
        operation_id="listReports",
    )
    def list(self, request):
        data = ReportOut(reports.available(request.user), many=True, context={"request": request}).data
        return Response({"items": data})

    def _definition(self):
        try:
            return reports.get(self.kwargs["report_key"])
        except KeyError as exc:
            from rest_framework.exceptions import NotFound

            raise NotFound("沒有這張報表") from exc

    @extend_schema(
        summary="跑一張報表（同步，回表格與 ECharts 設定）；參數用 query string，例如 ?days=7",
        responses=ReportResultOut,
        parameters=[
            OpenApiParameter("days", str),
            OpenApiParameter("warehouse", str),
            OpenApiParameter("type", str),
            OpenApiParameter("segment", str),
        ],
        operation_id="runReport",
    )
    def retrieve(self, request, report_key=None):
        definition = self._definition()
        try:
            _, params, result = reports.run(request.user, definition.key, request.query_params)
        except InvalidParams as exc:
            raise _bad_params(exc) from exc
        return Response(
            {
                "key": definition.key,
                "title": definition.title,
                "params": params,
                "columns": [{"key": k, "label": lbl} for k, lbl in result.columns],
                "rows": result.rows,
                "summary": [{"label": k, "value": v} for k, v in result.summary],
                "chart": result.chart,
            }
        )

    @extend_schema(
        summary="匯出報表 CSV（背景任務）；回任務，完成後到 /tasks/{id} 拿下載網址",
        request=ExportIn,
        responses={202: TaskOut},
        operation_id="exportReport",
    )
    @action(detail=True, methods=["post"])
    def runs(self, request, report_key=None):
        definition = self._definition()
        try:
            run = dataio.export_report(request.user, definition.key, request.data)
        except InvalidParams as exc:
            raise _bad_params(exc) from exc
        return Response(TaskOut(run, context={"request": request}).data, status=202)


class ExportViewSet(mixins.ListModelMixin, BaseViewSet):
    feature = "reports"
    serializer_class = TaskOut
    required_perms = {"list": "dataio.export.run"}
    api_tag = "reports"

    def get_queryset(self):
        return TaskRun.objects.filter(owner=self.request.user, task_name="dataio.export_report")

    @extend_schema(summary="我發起的報表匯出（最新的在前）", operation_id="listExports")
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)


class ColumnOut(serializers.Serializer):
    name = serializers.CharField()
    label = serializers.CharField()
    required = serializers.BooleanField()
    help = serializers.CharField()


class ImportFormatOut(serializers.Serializer):
    key = serializers.CharField()
    title = serializers.CharField()
    description = serializers.CharField()
    permission = serializers.CharField(source="perm")
    columns = ColumnOut(many=True)


class ImportFormatViewSet(BaseViewSet):
    feature = "dataio"
    required_perms = {"list": "dataio.import.run"}
    api_tag = "imports"

    @extend_schema(
        summary="我能用的匯入格式與欄位",
        responses=ImportFormatOut(many=True),
        operation_id="listImportFormats",
    )
    def list(self, request):
        return Response({"items": ImportFormatOut(imports.available(request.user), many=True).data})


class ImportOut(serializers.ModelSerializer):
    format = serializers.CharField(source="format_key")
    status = serializers.ChoiceField(choices=ImportJob.Status.choices)
    task_id = serializers.UUIDField(source="task_run_id", allow_null=True)

    class Meta:
        model = ImportJob
        fields = [
            "number",
            "format",
            "filename",
            "status",
            "total_rows",
            "valid_rows",
            "unchanged_rows",
            "error_rows",
            "rows",
            "summary",
            "task_id",
            "created_at",
            "applied_at",
        ]


class ImportIn(serializers.Serializer):
    format = serializers.CharField(help_text="匯入格式的 key，例如 catalog.sku_price")
    file = serializers.FileField(help_text="UTF-8 CSV，第一列是欄名")


class ImportViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    feature = "dataio"
    serializer_class = ImportOut
    lookup_field = "number"
    lookup_url_kwarg = "import_number"
    lookup_value_regex = "IM-[0-9]{8}-[0-9]{4}"
    required_perms = {
        "list": "dataio.import.run",
        "retrieve": "dataio.import.run",
        "create": "dataio.import.run",
        "apply": "dataio.import.run",
        "discard": "dataio.import.run",
    }
    parser_classes = [MultiPartParser, FormParser]
    api_tag = "imports"

    def get_queryset(self):
        return dataio.jobs_for(self.request.user)

    @extend_schema(summary="我上傳的匯入", operation_id="listImports")
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(summary="單一匯入（含逐列檢查結果）", operation_id="getImport")
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @extend_schema(
        summary="上傳 CSV：只檢查、產生預覽，不寫入；確認後再呼叫 apply",
        request={"multipart/form-data": ImportIn},
        responses={201: ImportOut},
        operation_id="createImport",
    )
    def create(self, request):
        body = ImportIn(data=request.data)
        body.is_valid(raise_exception=True)
        key = cleaned(body)["format"]
        if key not in imports.all_formats():
            raise serializers.ValidationError({"format": ["沒有這種匯入格式"]})
        upload = cleaned(body)["file"]
        job = dataio.create_import(request.user, key, upload.name, upload.read())
        response = Response(ImportOut(job).data, status=201)
        response["Location"] = f"/api/v1/imports/{job.number}"
        return response

    @extend_schema(
        summary="套用匯入（背景任務）", request=None, responses={202: ImportOut}, operation_id="applyImport"
    )
    @action(detail=True, methods=["post"])
    def apply(self, request, import_number=None):
        job = dataio.apply_import(request.user, get_object_or_404(self.get_queryset(), number=import_number))
        return Response(ImportOut(job).data, status=202)

    @extend_schema(
        summary="放棄匯入（沒有寫入任何資料）",
        request=None,
        responses=ImportOut,
        operation_id="discardImport",
    )
    @action(detail=True, methods=["post"])
    def discard(self, request, import_number=None):
        job = dataio.discard_import(
            request.user, get_object_or_404(self.get_queryset(), number=import_number)
        )
        return Response(ImportOut(job).data)


# ── 用中文問報表 ────────────────────────────────────


class ReportQueryIn(serializers.Serializer):
    question = serializers.CharField(max_length=300, help_text="例如：上個月退貨原因")


class ChipOut(serializers.Serializer):
    label = serializers.CharField()
    value = serializers.CharField()


class ReportQueryOut(serializers.Serializer):
    number = serializers.CharField()
    question = serializers.CharField()
    status = serializers.ChoiceField(choices=ReportQuery.Status.choices)
    report_key = serializers.CharField(allow_blank=True, help_text="planned 時才有")
    report_title = serializers.CharField(allow_blank=True)
    params = serializers.DictField(child=serializers.CharField())
    chips = ChipOut(many=True, help_text="給人看的條件，例如 期間：上個月")
    dropped = serializers.ListField(
        child=serializers.CharField(), help_text="AI 給了但不合法、改回預設的參數"
    )
    scope_note = serializers.CharField(allow_blank=True)
    rationale = serializers.CharField(allow_blank=True)
    alternatives = serializers.ListField(child=serializers.DictField(), help_text="[{key, title}] 相近的報表")
    error = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()
    executed_at = serializers.DateTimeField(allow_null=True)


def _query_out(user, query) -> dict:
    info = asks.describe(user, query)
    definition = info["definition"]
    return cast(
        dict,
        ReportQueryOut(
            {
                "number": query.number,
                "question": query.question,
                "status": query.status,
                "report_key": query.report_key,
                "report_title": definition.title if definition else "",
                "params": query.params,
                "chips": [{"label": k, "value": v} for k, v in info["chips"]],
                "dropped": query.dropped,
                "scope_note": info["scope_note"],
                "rationale": query.rationale,
                "alternatives": [{"key": d.key, "title": d.title} for d in info["alternatives"]],
                "error": query.error,
                "created_at": query.created_at,
                "executed_at": query.executed_at,
            }
        ).data,
    )


class ReportQueryViewSet(BaseViewSet):
    feature = "reports"
    lookup_url_kwarg = "query_number"
    lookup_value_regex = "RQ-[0-9]{8}-[0-9]{4,}"
    heavy_actions = ("create",)
    required_perms = {
        "create": "ai.report_query.run",
        "retrieve": "dataio.report.view",
        "execute": "dataio.report.view",
    }
    api_tag = "reports"

    @extend_schema(
        summary="用中文問報表：回 AI 選的報表與條件（還沒執行）；只會從你看得到的報表裡選",
        request=ReportQueryIn,
        responses={201: ReportQueryOut},
        operation_id="createReportQuery",
    )
    def create(self, request):
        body = ReportQueryIn(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            query = asks.ask(request.user, cleaned(body)["question"])
        except DomainError as exc:
            raise serializers.ValidationError({"question": [str(exc)]}) from exc
        response = Response(_query_out(request.user, query), status=201)
        response["Location"] = f"/api/v1/ai/report-queries/{query.number}"
        return response

    @extend_schema(
        summary="我的一筆提問（AI 選的報表與條件）", responses=ReportQueryOut, operation_id="getReportQuery"
    )
    def retrieve(self, request, query_number: str = ""):
        return Response(_query_out(request.user, asks.get(request.user, query_number)))

    @extend_schema(
        summary="執行提問選好的報表（跟 GET /reports/{key} 同一條路，權限再檢查一次）",
        request=None,
        responses=ReportResultOut,
        operation_id="executeReportQuery",
    )
    @action(detail=True, methods=["post"])
    def execute(self, request, query_number: str = ""):
        query = asks.get(request.user, query_number)
        try:
            definition, params, result = asks.execute(request.user, query)
        except DomainError as exc:
            raise serializers.ValidationError({"status": [str(exc)]}) from exc
        return Response(
            {
                "key": definition.key,
                "title": definition.title,
                "params": params,
                "columns": [{"key": k, "label": lbl} for k, lbl in result.columns],
                "rows": result.rows,
                "summary": [{"label": k, "value": v} for k, v in result.summary],
                "chart": result.chart,
            }
        )
