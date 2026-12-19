"""報表、匯入、匯出。報表和匯入格式都從註冊表來，所以新增一張報表或一種格式，API 不用改。"""

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from backoffice.platform.dataio import imports, reports
from backoffice.platform.dataio import services as dataio
from backoffice.platform.dataio.models import ImportJob
from backoffice.platform.dataio.reports import InvalidParams
from backoffice.platform.tasks.models import TaskRun

from .base import BaseViewSet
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
        key = body.validated_data["format"]
        if key not in imports.all_formats():
            raise serializers.ValidationError({"format": ["沒有這種匯入格式"]})
        upload = body.validated_data["file"]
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
