from django.urls import path

from . import views

PREFIX = "stocktakes/"
app_name = "stocktakes"

urlpatterns = [
    path("", views.StockCountListView.as_view(), name="list"),
    path("new/", views.StockCountCreateView.as_view(), name="create"),
    path("<str:number>/", views.StockCountDetailView.as_view(), name="detail"),
    path("<str:number>/submit/", views.SubmitView.as_view(), name="submit"),
    path("<str:number>/approve/", views.ApproveView.as_view(), name="approve"),
    path("<str:number>/return/", views.ReturnView.as_view(), name="return"),
    path("<str:number>/cancel/", views.CancelView.as_view(), name="cancel"),
]
