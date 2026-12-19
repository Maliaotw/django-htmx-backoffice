from django.urls import path

from . import views

PREFIX = "stock/returns/"
app_name = "stockreturns"

urlpatterns = [
    path("", views.ReturnReceiptListView.as_view(), name="list"),
    path("<str:number>/", views.ReturnReceiptDetailView.as_view(), name="detail"),
]
