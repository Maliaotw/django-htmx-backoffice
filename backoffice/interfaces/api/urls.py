from django.urls import include, path
from rest_framework.routers import SimpleRouter

from .docs import DocsView, SchemaView
from .v1 import catalog, customers, dataio, inventory, orders, platform, portal, pricing, tickets

router = SimpleRouter(trailing_slash=False)
router.include_format_suffixes = False
router.register("tasks", platform.TaskViewSet, basename="task")
router.register("notifications", platform.NotificationViewSet, basename="notification")
router.register("skus", catalog.SkuViewSet, basename="sku")
router.register("customers", customers.CustomerViewSet, basename="customer")
router.register("segments", customers.SegmentViewSet, basename="segment")
router.register("orders", orders.OrderViewSet, basename="order")
router.register("tickets", tickets.TicketViewSet, basename="ticket")
router.register("ai/accuracy", tickets.AccuracyView, basename="ai-accuracy")
router.register("ai/report-queries", dataio.ReportQueryViewSet, basename="report-query")
router.register("warehouses", inventory.WarehouseViewSet, basename="warehouse")
router.register("stock-levels", inventory.StockLevelViewSet, basename="stock-level")
router.register("stock-movements", inventory.StockMovementViewSet, basename="stock-movement")
router.register("stock-adjustments", inventory.StockAdjustmentViewSet, basename="stock-adjustment")
router.register("purchase-orders", inventory.PurchaseOrderViewSet, basename="purchase-order")
router.register("return-receipts", inventory.ReturnReceiptViewSet, basename="return-receipt")
router.register("price-rules", pricing.PriceRuleViewSet, basename="price-rule")
router.register("pricing/quote", pricing.QuoteViewSet, basename="quote")
router.register("reports", dataio.ReportViewSet, basename="report")
router.register("exports", dataio.ExportViewSet, basename="export")
router.register("import-formats", dataio.ImportFormatViewSet, basename="import-format")
router.register("imports", dataio.ImportViewSet, basename="import")
router.register("portal/orders", portal.PortalOrderViewSet, basename="portal-order")
router.register("portal/tickets", portal.PortalTicketViewSet, basename="portal-ticket")

app_name = "api"

urlpatterns = [
    path("me", platform.MeView.as_view(), name="me"),
    path("categories", catalog.CategoryView.as_view(), name="categories"),
    path("openapi.json", SchemaView.as_view(), name="schema"),
    path("docs", DocsView.as_view(url_name="api:schema"), name="docs"),
    path("", include(router.urls)),
]
