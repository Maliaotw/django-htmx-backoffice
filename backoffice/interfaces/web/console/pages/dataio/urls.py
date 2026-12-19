from django.urls import path

from . import views

PREFIX = "data/"
app_name = "dataio"

urlpatterns = [
    path("", views.DataHomeView.as_view(), name="home"),
    path("upload/", views.UploadView.as_view(), name="upload"),
    path("template/<str:key>/", views.TemplateDownloadView.as_view(), name="template"),
    path("imports/<str:number>/", views.ImportDetailView.as_view(), name="import"),
    path("imports/<str:number>/apply/", views.ApplyView.as_view(), name="apply"),
    path("imports/<str:number>/discard/", views.DiscardView.as_view(), name="discard"),
]
