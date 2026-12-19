from django.urls import path

from . import views

PREFIX = "api/"
app_name = "api_docs"

urlpatterns = [
    path("", views.ApiGuideView.as_view(), name="guide"),
    path("tokens/", views.TokenCreateView.as_view(), name="token-create"),
    path("tokens/<uuid:pk>/revoke/", views.TokenRevokeView.as_view(), name="token-revoke"),
]
