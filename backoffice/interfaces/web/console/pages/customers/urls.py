from django.urls import path

from . import views

PREFIX = "customers/"
app_name = "customers"

urlpatterns = [
    path("", views.CustomerListView.as_view(), name="list"),
    path("<str:number>/", views.CustomerDetailView.as_view(), name="detail"),
    path("<str:number>/reveal/", views.RevealContactView.as_view(), name="reveal"),
    path("<str:number>/interactions/new/", views.InteractionCreateView.as_view(), name="interaction-create"),
]
