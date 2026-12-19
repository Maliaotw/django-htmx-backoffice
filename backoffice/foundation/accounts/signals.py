from django.db.models.signals import m2m_changed, post_save
from django.dispatch import receiver

from .models import Role, User
from .permissions import invalidate


@receiver(m2m_changed, sender=User.roles.through)
def _user_roles_changed(sender, instance, action, reverse, pk_set, **kwargs):
    if not action.startswith("post_"):
        return
    if reverse:  # 從角色那端改：instance 是 Role
        invalidate(pk_set or instance.users.values_list("pk", flat=True))
    else:
        invalidate([instance.pk])


@receiver(m2m_changed, sender=Role.permissions.through)
def _role_perms_changed(sender, instance, action, reverse, pk_set, **kwargs):
    if not action.startswith("post_"):
        return
    roles = Role.objects.filter(pk__in=pk_set or []) if reverse else [instance]
    ids = set()
    for role in roles:
        ids.update(role.users.values_list("pk", flat=True))
    invalidate(ids)


@receiver(post_save, sender=User)
def _user_saved(sender, instance, **kwargs):
    invalidate([instance.pk])


@receiver(post_save, sender=Role)
def _role_saved(sender, instance, **kwargs):
    invalidate(instance.users.values_list("pk", flat=True))
