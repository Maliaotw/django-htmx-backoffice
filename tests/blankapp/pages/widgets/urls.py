from django.urls import path

from . import views

PREFIX = "widgets/"
app_name = "widgets"
urlpatterns = [path("", views.WidgetListView.as_view(), name="list")]
