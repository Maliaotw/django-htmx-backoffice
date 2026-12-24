from django.urls import path

from . import views

PREFIX = "pricing/"
app_name = "pricing"

urlpatterns = [
    path("rules/", views.RuleListView.as_view(), name="list"),
    path("rules/new/", views.RuleEditView.as_view(), name="create"),
    path("rules/simulate/", views.SimulateView.as_view(), name="simulate"),
    path("rules/<str:number>/", views.RuleEditView.as_view(), name="detail"),
    path("rules/<str:number>/approve/", views.ApproveView.as_view(), name="approve"),
    path("rules/<str:number>/reject/", views.RejectView.as_view(), name="reject"),
    path("rules/<str:number>/disable/", views.DisableView.as_view(), name="disable"),
    path("tiers/", views.TierView.as_view(), name="tiers"),
    path("tiers/upgrade/", views.TierUpgradeView.as_view(), name="tiers-upgrade"),
]
