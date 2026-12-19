from django.urls import path

from . import views

PREFIX = "stock/"
app_name = "stock"

urlpatterns = [
    path("", views.StockListView.as_view(), name="list"),
    path("movements/", views.MovementListView.as_view(), name="movements"),
    path("<uuid:pk>/adjust/", views.AdjustView.as_view(), name="adjust"),
    path("<uuid:pk>/safety/", views.SafetyStockView.as_view(), name="safety"),
    path("<uuid:pk>/transfer/", views.TransferView.as_view(), name="transfer"),
]
