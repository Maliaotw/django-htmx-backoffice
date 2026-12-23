import os

from .base import *  # noqa: F403
from .base import BACKOFFICE_VIEW_MODULES, CONSOLE_PAGE_PACKAGES, INSTALLED_APPS

DEBUG = False
DEMO_MODE = True
DEMO_READONLY = False  # 測試要改設定；唯讀行為另外用 override_settings 測
ENVIRONMENT = "test"
SECRET_KEY = "test-secret"
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_BROKER_URL = "memory://"
AI_SVC_URL = ""  # 預設在同一個程序裡跑假模型；ai-svc 的測試自己接上 ASGI 應用
MAILERS = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}
MEDIA_ROOT = os.environ.get("TEST_MEDIA_ROOT", "/tmp/backoffice-test-media")
TASK_LOG_LIVE_BACKEND = "memory"
TASKLOG_STORAGE = {
    "BACKEND": "django.core.files.storage.FileSystemStorage",
    "OPTIONS": {"location": os.environ.get("TEST_TASK_LOG_ROOT", "/tmp/backoffice-test-tasklogs")},
}
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    "tasklogs": TASKLOG_STORAGE,
}

# 驗收用：一個空白業務 app，只靠註冊掛上選單、權限、設定
INSTALLED_APPS = [*INSTALLED_APPS, "tests.blankapp"]
BACKOFFICE_VIEW_MODULES = [*BACKOFFICE_VIEW_MODULES, "tests.blankapp"]
CONSOLE_PAGE_PACKAGES = [*CONSOLE_PAGE_PACKAGES, "tests.blankapp.pages"]
