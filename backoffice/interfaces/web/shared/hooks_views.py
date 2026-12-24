"""內建 Webhook 收件匣的網址。

公開、不要登入、不檢查 CSRF：靠 HMAC 簽章認人（platform/webhooks/receiver.py）。
"""

from django.http import JsonResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from backoffice.foundation.accounts.access import PUBLIC, RequiredPermMixin
from backoffice.platform.webhooks import receiver

MAX_BODY = 64 * 1024


@method_decorator(csrf_exempt, name="dispatch")
class InboxView(RequiredPermMixin, View):
    required_perm = PUBLIC
    http_method_names = ["post"]

    def post(self, request, endpoint_id):
        if len(request.body) > MAX_BODY:
            return JsonResponse({"error": "too_large"}, status=413)
        status, data = receiver.receive(endpoint_id, request.headers, request.body)
        return JsonResponse(data, status=status)
