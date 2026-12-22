"""手機工單收件匣改卡片。"""

import pytest

pytestmark = pytest.mark.django_db


def test_ticket_inbox_has_phone_cards(demo, shop):
    """工單收件匣：640 px 以下用卡片（sm:hidden），桌機用表格（hidden sm:table），兩份資料一樣。"""
    from django.test import Client

    from backoffice.domain.aftersales.models import Ticket
    from tests.conftest import login_as

    Ticket.objects.create(
        number="T-20261222-9998",
        customer=shop["recent_line"].order.customer,
        order=shop["recent_line"].order,
        type="inquiry",
        subject="想問尺寸",
        description="M 和 L 差多少",
    )
    page = login_as(Client(), demo["manager"]).get("/console/tickets/?tab=all").content.decode()
    assert 'class="divide-y divide-base-300 sm:hidden"' in page and 'class="table hidden sm:table"' in page
    assert page.count("data-ticket-row") >= 2 and page.count("T-20261222-9998") >= 2
