"""前台用顧客的話：「等你回覆」、回覆按鈕、會員選單標出目前頁。"""

import pytest

from backoffice.interfaces.web.shared.templatetags.backoffice import portal_ticket_status, portal_ticket_tone

pytestmark = pytest.mark.django_db


class _T:
    def __init__(self, status):
        self.status = status

    def get_status_display(self):
        return {"in_progress": "處理中", "awaiting_customer": "待顧客回覆"}[self.status]


def test_portal_status_uses_customer_words():
    assert portal_ticket_status(_T("awaiting_customer")) == "等你回覆"
    assert portal_ticket_status(_T("in_progress")) == "處理中"
    assert portal_ticket_tone("awaiting_customer") == "warning-solid"
    assert portal_ticket_tone("awaiting_receipt") == "warning-solid"
    assert portal_ticket_tone("closed") == "neutral"


def test_portal_nav_marks_current_page_and_reply_button(demo, shop):
    from django.test import Client

    from backoffice.domain.aftersales.models import Ticket
    from tests.conftest import login_as

    c = login_as(Client(), demo["customer"], realm="portal")
    page = c.get("/me/orders/").content.decode()
    assert 'aria-current="page">我的訂單</a>' in page and 'aria-current="page">客服工單' not in page
    detail = c.get("/me/orders/O-TEST-0001/").content.decode()
    assert 'aria-current="page">我的訂單</a>' in detail
    ticket = Ticket.objects.create(
        customer=shop["recent_line"].order.customer,
        order=shop["recent_line"].order,
        number="T-20261222-9999",
        type="inquiry",
        subject="想問尺寸",
        description="M 和 L 差多少",
        status="awaiting_customer",
    )
    tickets = c.get("/me/tickets/").content.decode()
    assert ticket.number in tickets and "等你回覆" in tickets and '#reply">回覆客服' in tickets
    assert 'aria-current="page">客服工單</a>' in tickets
    order_page = c.get(f"/me/orders/{ticket.order.number}/").content.decode()
    assert "等你回覆" in order_page and "待顧客回覆" not in order_page and '#reply">回覆客服' in order_page
