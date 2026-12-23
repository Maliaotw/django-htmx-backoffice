from .base import *  # noqa: F403
from .base import TASKLOG_STORAGE, env_bool

DEBUG = env_bool("DEBUG", True)
DEMO_MODE = env_bool("DEMO_MODE", True)
DEMO_READONLY = env_bool("DEMO_READONLY", False)  # 開發時要能改設定
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    "tasklogs": TASKLOG_STORAGE,
}
