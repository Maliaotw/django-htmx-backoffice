import pytest
from django.core.cache import cache
from django.core.management import call_command

from backoffice.foundation.accounts.models import Department, Permission, Role, User
from backoffice.foundation.accounts.services.registry_sync import sync_permissions


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def demo(db):
    """seed_demo 的組織、角色與帳號。"""
    call_command("seed_demo", "--org-only", verbosity=0)
    return {u.email.split("@")[0]: u for u in User.objects.all()}


@pytest.fixture
def perms(db):
    sync_permissions()
    return Permission.objects


def make_role(key, codes, *, scope="own_dept", identity="console"):
    sync_permissions()
    role, _ = Role.objects.get_or_create(
        key=key, defaults={"name": key, "scope": scope, "identity": identity}
    )
    role.permissions.set(Permission.objects.filter(code__in=codes))
    return role


def make_staff(email, *, dept=None, roles=(), password="pw-123456789"):
    user = User.objects.create_user(
        email=email, password=password, name=email.split("@")[0], kind=User.Kind.STAFF, department=dept
    )
    user.roles.set(roles)
    return user


@pytest.fixture
def depts(db):
    hq = Department.objects.create(name="總部", code="hq")
    cs = Department.objects.create(name="客服部", code="cs", parent=hq)
    cs1 = Department.objects.create(name="客服一組", code="cs-1", parent=cs)
    cs2 = Department.objects.create(name="客服二組", code="cs-2", parent=cs)
    return {"hq": hq, "cs": cs, "cs1": cs1, "cs2": cs2}


def login_as(client, user, realm="console"):
    """直接在指定入口建立 session（cookie 名稱依入口而不同）。"""
    from django.conf import settings
    from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
    from django.contrib.sessions.backends.db import SessionStore

    from backoffice.foundation.accounts.realms import REALMS

    session = SessionStore()
    session[SESSION_KEY] = str(user.pk)
    session[BACKEND_SESSION_KEY] = "django.contrib.auth.backends.ModelBackend"
    session[HASH_SESSION_KEY] = user.get_session_auth_hash()
    session.save()
    client.cookies[REALMS[realm].cookie_name] = session.session_key
    assert settings.SESSION_ENGINE
    return client


@pytest.fixture
def shop(demo):
    from tests import shop as builder

    return builder.build(demo)


@pytest.fixture
def run_on_commit(django_capture_on_commit_callbacks):
    """在測試裡讓 transaction.on_commit 的事件（例如建單後跑 AI 分類）立刻執行。"""

    def runner(func, *args, **kwargs):
        with django_capture_on_commit_callbacks(execute=True):
            return func(*args, **kwargs)

    return runner
