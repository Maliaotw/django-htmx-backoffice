from django.urls import path

from . import views

PREFIX = "reports/"
app_name = "reports"

urlpatterns = [path("ai-accuracy/", views.AIAccuracyView.as_view(), name="ai-accuracy")]
