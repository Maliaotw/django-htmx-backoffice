from django.urls import path

from backoffice.interfaces.web.shared import account_views, auth_views

from . import views

app_name = "superadmin"

urlpatterns = [
    path("", views.OverviewView.as_view(), name="overview"),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("auth/handoff/", auth_views.HandoffView.as_view(), name="handoff"),
    path("me/", account_views.ProfileView.as_view(), name="me"),
    path("permissions/", views.PermissionMatrixView.as_view(), name="permissions"),
    path("permissions/save/", views.MatrixSaveView.as_view(), name="permissions-save"),
    path("permissions/roles/new/", views.RoleCreateView.as_view(), name="role-create"),
    path("permissions/lookup/", views.PermissionLookupView.as_view(), name="permission-lookup"),
    path("permissions/<str:code>/", views.PermissionImpactView.as_view(), name="permission-impact"),
    path("audit/", views.AuditListView.as_view(), name="audit"),
    path("errors/", views.ErrorLogView.as_view(), name="errors"),
    path("settings/", views.SettingsEditView.as_view(), name="settings"),
    path("demo/", views.DemoDataView.as_view(), name="demo"),
    path("features/", views.FeaturesView.as_view(), name="features"),
    path("features/<str:name>/", views.FeatureToggleView.as_view(), name="feature-toggle"),
    path("webhooks/", views.WebhooksView.as_view(), name="webhooks"),
    path("webhooks/endpoints/new/", views.WebhookEndpointFormView.as_view(), name="webhook-create"),
    path("webhooks/endpoints/<uuid:pk>/edit/", views.WebhookEndpointFormView.as_view(), name="webhook-edit"),
    path(
        "webhooks/endpoints/<uuid:pk>/<slug:action>/",
        views.WebhookEndpointActionView.as_view(),
        name="webhook-action",
    ),
    path("webhooks/deliveries/<uuid:pk>/replay/", views.WebhookReplayView.as_view(), name="webhook-replay"),
    path("notifications/", account_views.NotificationListView.as_view(), name="notifications"),
    path("notifications/bell/", account_views.NotificationBellView.as_view(), name="notifications-bell"),
    path("notifications/read/", account_views.NotificationReadView.as_view(), name="notifications-read-all"),
    path(
        "notifications/<uuid:pk>/read/",
        account_views.NotificationReadView.as_view(),
        name="notifications-read",
    ),
]
