from django.urls import path

from . import views

PREFIX = "settings/"
app_name = "settings"

urlpatterns = [path("", views.SettingsView.as_view(), name="index")]
