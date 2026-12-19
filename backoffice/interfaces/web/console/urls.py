from django.urls import path

from backoffice.interfaces.web.shared import account_views, auth_views

from . import views
from .discovery import page_urlpatterns

app_name = "console"

urlpatterns = [
    path("", views.DashboardView.as_view(), name="dashboard"),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("auth/handoff/", auth_views.HandoffView.as_view(), name="handoff"),
    path("me/", account_views.ProfileView.as_view(), name="me"),
    path("notifications/", account_views.NotificationListView.as_view(), name="notifications"),
    path("notifications/bell/", account_views.NotificationBellView.as_view(), name="notifications-bell"),
    path("notifications/read/", account_views.NotificationReadView.as_view(), name="notifications-read-all"),
    path(
        "notifications/<uuid:pk>/read/",
        account_views.NotificationReadView.as_view(),
        name="notifications-read",
    ),
    *page_urlpatterns(),
]
