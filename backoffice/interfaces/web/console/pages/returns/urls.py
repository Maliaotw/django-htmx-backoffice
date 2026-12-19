from django.urls import path

from . import views

PREFIX = "returns/"
app_name = "returns"

urlpatterns = [
    path("", views.ReturnFlowListView.as_view(), name="list"),
]
