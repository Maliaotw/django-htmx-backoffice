from django.urls import path

from . import views

PREFIX = "products/"
app_name = "products"

urlpatterns = [
    path("", views.ProductListView.as_view(), name="list"),
    path("new/", views.ProductCreateView.as_view(), name="create"),
    path("batch/", views.ProductBatchView.as_view(), name="batch"),
    path("<str:code>/", views.ProductEditView.as_view(), name="edit"),
]
