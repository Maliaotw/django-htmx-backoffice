from django.urls import path

from . import views

PREFIX = "reports/"
app_name = "reports"

urlpatterns = [
    path("", views.ReportCenterView.as_view(), name="center"),
    path("ai-accuracy/", views.AIAccuracyView.as_view(), name="ai-accuracy"),
    path("ask/", views.AskView.as_view(), name="ask"),
    path("ask/<str:number>/run/", views.AskRunView.as_view(), name="ask-run"),
    path("<str:key>/", views.ReportView.as_view(), name="detail"),
    path("<str:key>/export/", views.ExportView.as_view(), name="export"),
]
