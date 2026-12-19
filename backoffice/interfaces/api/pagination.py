from rest_framework.pagination import CursorPagination, LimitOffsetPagination
from rest_framework.response import Response


class Page(LimitOffsetPagination):
    """一般列表：limit/offset（預設 20、上限 100），回 count。"""

    default_limit = 20
    max_limit = 100

    def get_paginated_response(self, data):
        return Response({"count": self.count, "limit": self.limit, "offset": self.offset, "items": data})

    def get_paginated_response_schema(self, schema):
        return {
            "type": "object",
            "required": ["count", "limit", "offset", "items"],
            "properties": {
                "count": {"type": "integer"},
                "limit": {"type": "integer"},
                "offset": {"type": "integer"},
                "items": schema,
            },
        }


class Cursor(CursorPagination):
    """只增不改的流水帳（工單訊息、歷程）：游標分頁，不會因為新資料插入而跳號。"""

    page_size = 50
    max_page_size = 100
    page_size_query_param = "limit"
    ordering = ("created_at", "id")

    def get_paginated_response(self, data):
        next_link = self.get_next_link()
        cursor = None
        if next_link:
            from urllib.parse import parse_qs, urlparse

            cursor = parse_qs(urlparse(next_link).query).get(self.cursor_query_param, [None])[0]
        return Response({"next_cursor": cursor, "items": data})

    def get_paginated_response_schema(self, schema):
        return {
            "type": "object",
            "required": ["next_cursor", "items"],
            "properties": {"next_cursor": {"type": "string", "nullable": True}, "items": schema},
        }
