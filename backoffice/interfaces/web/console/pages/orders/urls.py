from django.urls import path

from . import views

PREFIX = "orders/"
app_name = "orders"

urlpatterns = [
    path("", views.OrderListView.as_view(), name="list"),
    path("new/", views.OrderCreateView.as_view(), name="create"),
    path("new/quote/", views.QuoteView.as_view(), name="quote"),
    path("<str:number>/", views.OrderDetailView.as_view(), name="detail"),
    path("<str:number>/ship/", views.ShipView.as_view(), name="ship"),
]
