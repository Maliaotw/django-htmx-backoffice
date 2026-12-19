from django.apps import AppConfig


class ReportingConfig(AppConfig):
    default = True
    name = "backoffice.integration.reporting"
    label = "reporting"
    verbose_name = "報表與匯入格式"

    def ready(self):
        from . import imports, reports  # noqa: F401  宣告報表與匯入格式
