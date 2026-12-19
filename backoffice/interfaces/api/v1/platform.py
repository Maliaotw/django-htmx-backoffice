"""共用、任務中心、通知。"""

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import mixins, serializers
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from backoffice.foundation.accounts.permissions import effective_codes
from backoffice.foundation.core.registry import LOGIN
from backoffice.platform.notifications import services as notifications
from backoffice.platform.notifications.models import Notification
from backoffice.platform.tasks import services as tasks
from backoffice.platform.tasks.models import TaskRun

from ..exceptions import problem
from .base import BaseViewSet


class TokenInfo(serializers.Serializer):
    prefix = serializers.CharField()
    scopes = serializers.ListField(child=serializers.CharField())
    expires_at = serializers.DateTimeField()


class MeOut(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    departments = serializers.ListField(child=serializers.DictField())
    roles = serializers.ListField(child=serializers.CharField())
    permissions = serializers.ListField(child=serializers.CharField(), help_text="有效權限碼")
    token = TokenInfo(allow_null=True)


class MeView(APIView):
    required_perms = LOGIN
    api_tag = "共用"

    @extend_schema(
        summary="自己的角色、部門與有效權限；用權杖時另列 scope", responses=MeOut, operation_id="getMe"
    )
    def get(self, request):
        user = request.user
        token = request.auth if getattr(request.auth, "scopes", None) is not None else None
        data = {
            "id": user.pk,
            "name": user.name,
            "departments": [{"id": str(user.department_id), "name": user.department.name}]
            if user.department_id
            else [],
            "roles": [r.name for r in user.roles.all()],
            "permissions": sorted(effective_codes(user)),
            "token": {"prefix": token.prefix, "scopes": token.scopes, "expires_at": token.expires_at}
            if token
            else None,
        }
        return Response(MeOut(data).data)


class TaskOut(serializers.ModelSerializer):
    kind = serializers.CharField(source="task_name")
    name = serializers.CharField(source="display_name")
    result_url = serializers.SerializerMethodField()
    error = serializers.SerializerMethodField()

    class Meta:
        model = TaskRun
        fields = [
            "id",
            "kind",
            "name",
            "status",
            "progress",
            "result",
            "result_url",
            "error",
            "created_at",
            "finished_at",
            "duration_ms",
        ]

    def get_result_url(self, run) -> str | None:
        return f"/console/tasks/{run.pk}/download/" if tasks.result_available(run) else None

    def get_error(self, run) -> dict | None:
        if not run.error:
            return None
        return {
            "type": "about:blank",
            "title": "任務失敗",
            "status": 500,
            "code": "task_failed",
            "detail": run.error,
        }


class TaskViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    """任務中心：預設只看得到自己發起的任務。取消與重試：本人或有 tasks.run.manage。"""

    serializer_class = TaskOut
    lookup_url_kwarg = "task_id"
    required_perms = {"list": LOGIN, "retrieve": LOGIN, "cancel": LOGIN, "retry": LOGIN}
    api_tag = "tasks"

    def get_queryset(self):
        return tasks.visible_runs(
            self.request.user, department=self.request.query_params.get("scope") == "department"
        )

    def get_object(self):
        qs = tasks.visible_runs(self.request.user, department=True) | tasks.visible_runs(self.request.user)
        return get_object_or_404(qs.distinct(), pk=self.kwargs["task_id"])

    @extend_schema(summary="任務列表", operation_id="listTasks")
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(summary="單一任務", operation_id="getTask")
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @extend_schema(summary="取消任務", request=None, responses=TaskOut, operation_id="cancelTask")
    @action(detail=True, methods=["post"])
    def cancel(self, request, task_id=None):
        run = self.get_object()
        if not tasks.cancel(request.user, run):
            return problem(409, "invalid_transition", "任務已經結束", "只能取消排隊中或執行中的任務")
        return Response(TaskOut(run).data)

    @extend_schema(summary="重試任務", request=None, responses={202: TaskOut}, operation_id="retryTask")
    @action(detail=True, methods=["post"])
    def retry(self, request, task_id=None):
        try:
            run = tasks.retry(request.user, self.get_object())
        except ValueError as exc:
            return problem(409, "invalid_transition", "不能重試", str(exc))
        return Response(TaskOut(run).data, status=202)


class NotificationOut(serializers.ModelSerializer):
    kind = serializers.CharField(source="type")
    link = serializers.CharField(source="url", allow_null=True)
    read = serializers.BooleanField(source="is_read")

    class Meta:
        model = Notification
        fields = ["id", "kind", "title", "body", "link", "read", "created_at"]


class NotificationViewSet(mixins.ListModelMixin, BaseViewSet):
    serializer_class = NotificationOut
    lookup_url_kwarg = "notification_id"
    required_perms = {"list": LOGIN, "unread_count": LOGIN, "read": LOGIN, "read_all": LOGIN}
    api_tag = "notifications"

    def get_queryset(self):
        qs = notifications.for_user(self.request.user)
        if self.request.query_params.get("unread") in ("1", "true"):
            qs = qs.filter(read_at__isnull=True)
        return qs

    @extend_schema(summary="通知列表（本人）", operation_id="listNotifications")
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(
        summary="未讀數",
        operation_id="getUnreadCount",
        responses=inline_serializer("UnreadCount", {"count": serializers.IntegerField()}),
    )
    @action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        return Response({"count": notifications.unread_count(request.user)})

    @extend_schema(
        summary="標為已讀", request=None, responses={204: None}, operation_id="markNotificationRead"
    )
    @action(detail=True, methods=["post"])
    def read(self, request, notification_id=None):
        get_object_or_404(notifications.for_user(request.user), pk=notification_id)
        notifications.mark_read(request.user, [notification_id])
        return Response(status=204)

    @extend_schema(
        summary="全部標為已讀",
        request=None,
        operation_id="markAllNotificationsRead",
        responses=inline_serializer("ReadAll", {"updated": serializers.IntegerField()}),
    )
    @action(detail=False, methods=["post"], url_path="read-all")
    def read_all(self, request):
        return Response({"updated": notifications.mark_read(request.user)})
