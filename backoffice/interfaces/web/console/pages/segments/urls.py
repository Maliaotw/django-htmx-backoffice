from django.urls import path

from . import views

PREFIX = "segments/"
app_name = "segments"

urlpatterns = [
    path("", views.SegmentsView.as_view(), name="index"),
    path("recompute/", views.RecomputeView.as_view(), name="recompute"),
]
