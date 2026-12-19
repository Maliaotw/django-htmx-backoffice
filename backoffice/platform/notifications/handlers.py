"""訂閱 foundation 發出的事件，轉成通知。平台訂閱下層事件，不反過來。"""

from backoffice.foundation.core import events

from .services import notify, users_by_ids


@events.subscribe("accounts.permissions_changed")
def on_permissions_changed(user_ids, title, body="", **_):
    notify(users_by_ids(user_ids), "accounts.role_changed", title, body, url="/console/me/")
