from django.db.models.signals import post_migrate

from backoffice.foundation.core.apps import RegistryAppConfig


class AccountsConfig(RegistryAppConfig):
    default = True
    name = "backoffice.foundation.accounts"
    label = "accounts"
    verbose_name = "帳號與權限"

    def ready(self):
        super().ready()
        from . import signals  # noqa: F401

        post_migrate.connect(_sync_after_migrate, sender=self)


def _sync_after_migrate(**kwargs):
    from .services.registry_sync import sync_permissions

    sync_permissions()
