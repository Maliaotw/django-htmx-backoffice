from django.urls import path

from backoffice.interfaces.web.shared import account_views, auth_views

from . import views

app_name = "portal"

urlpatterns = [
    path("", views.HomeView.as_view(), name="home"),
    path("accounts/login/", auth_views.LoginView.as_view(), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("accounts/register/", auth_views.RegisterView.as_view(), name="register"),
    path(
        "accounts/password-reset/",
        auth_views.PasswordResetRequestView.as_view(),
        name="password-reset",
    ),
    path(
        "accounts/password-reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(),
        name="password-reset-confirm",
    ),
    path("accounts/handoff/", auth_views.HandoffView.as_view(), name="handoff"),
    path("accounts/demo-login/<slug:key>/", auth_views.DemoLoginView.as_view(), name="demo-login"),
    path("me/", views.MemberHomeView.as_view(), name="me"),
    path("me/orders/", views.MyOrdersView.as_view(), name="orders"),
    path("me/orders/<str:number>/", views.OrderDetailView.as_view(), name="order-detail"),
    path("me/orders/<str:number>/return/", views.ApplyView.as_view(), name="apply"),
    path("me/tickets/", views.MyTicketsView.as_view(), name="tickets"),
    path("me/tickets/new/", views.ContactView.as_view(), name="contact"),
    path("me/tickets/attachments/<uuid:pk>/", views.AttachmentView.as_view(), name="attachment"),
    path("me/tickets/<str:number>/", views.TicketDetailView.as_view(), name="ticket-detail"),
    path("me/profile/", account_views.ProfileView.as_view(), name="profile"),
    path("me/notifications/", account_views.NotificationListView.as_view(), name="notifications"),
    path("me/notifications/bell/", account_views.NotificationBellView.as_view(), name="notifications-bell"),
    path(
        "me/notifications/read/", account_views.NotificationReadView.as_view(), name="notifications-read-all"
    ),
    path(
        "me/notifications/<uuid:pk>/read/",
        account_views.NotificationReadView.as_view(),
        name="notifications-read",
    ),
]
