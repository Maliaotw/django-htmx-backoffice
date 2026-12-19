from django.urls import path

from . import views

PREFIX = "tasks/"
app_name = "tasks"

urlpatterns = [
    path("", views.TaskListView.as_view(), name="list"),
    path("demo/", views.DemoTaskView.as_view(), name="demo"),
    path("<uuid:pk>/row/", views.TaskRowView.as_view(), name="row"),
    path("<uuid:pk>/cancel/", views.TaskCancelView.as_view(), name="cancel"),
    path("<uuid:pk>/retry/", views.TaskRetryView.as_view(), name="retry"),
    path("<uuid:pk>/download/", views.TaskDownloadView.as_view(), name="download"),
]
