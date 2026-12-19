from django.urls import path

from . import views

PREFIX = "purchases/"
app_name = "purchases"

urlpatterns = [
    path("", views.PurchaseListView.as_view(), name="list"),
    path("new/", views.PurchaseCreateView.as_view(), name="create"),
    path("<str:number>/", views.PurchaseDetailView.as_view(), name="detail"),
    path("<str:number>/order/", views.PlaceOrderView.as_view(), name="order"),
    path("<str:number>/receive/", views.ReceiveView.as_view(), name="receive"),
    path("<str:number>/cancel/", views.CancelView.as_view(), name="cancel"),
]
