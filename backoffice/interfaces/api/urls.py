from django.urls import include, path
from rest_framework.routers import SimpleRouter

from .docs import DocsView, SchemaView
from .v1 import catalog, customers, orders, platform, tickets

router = SimpleRouter(trailing_slash=False)
router.include_format_suffixes = False
router.register("tasks", platform.TaskViewSet, basename="task")
router.register("notifications", platform.NotificationViewSet, basename="notification")
router.register("skus", catalog.SkuViewSet, basename="sku")
router.register("customers", customers.CustomerViewSet, basename="customer")
router.register("orders", orders.OrderViewSet, basename="order")
router.register("tickets", tickets.TicketViewSet, basename="ticket")
router.register("ai/accuracy", tickets.AccuracyView, basename="ai-accuracy")

app_name = "api"

urlpatterns = [
    path("me", platform.MeView.as_view(), name="me"),
    path("categories", catalog.CategoryView.as_view(), name="categories"),
    path("openapi.json", SchemaView.as_view(), name="schema"),
    path("docs", DocsView.as_view(url_name="api:schema"), name="docs"),
    path("", include(router.urls)),
]
