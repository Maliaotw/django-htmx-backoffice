from django.db import models

from backoffice.foundation.core.models import SoftDeleteModel


class Widget(SoftDeleteModel):
    name = models.CharField(max_length=50)

    def __str__(self):
        return self.name
