"""共用設定。環境變數只在這裡讀；各環境檔只覆寫差異。"""

import os
from pathlib import Path
from urllib.parse import urlsplit

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent.parent
WEB_DIR = BASE_DIR / "backoffice" / "interfaces" / "web"


def env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).lower() in {"1", "true", "yes", "on"}


SECRET_KEY = os.environ.get("SECRET_KEY", "dev-insecure-key-change-me")
DEBUG = env_bool("DEBUG", False)
ENVIRONMENT = os.environ.get("ENVIRONMENT", "dev")  # dev / demo / prod
DEMO_MODE = env_bool("DEMO_MODE", False)
# 公開示範站唯讀：功能開關、系統設定、角色與人員只能看（預設跟著 DEMO_MODE；本機 compose 設 0 才能改）
DEMO_READONLY = env_bool("DEMO_READONLY", DEMO_MODE)
ALLOWED_HOSTS = [h for h in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h]
# 內建 Webhook 收件匣：worker 用這個網址把事件送回自己（單一容器是 127.0.0.1:PORT，compose 是 http://web:8000）
WEBHOOK_SELF_URL = os.environ.get("WEBHOOK_SELF_URL", f"http://127.0.0.1:{os.environ.get('PORT', '8000')}")
WEBHOOK_ALLOW_INSECURE = env_bool("WEBHOOK_ALLOW_INSECURE", False)  # 本機測試才開：允許 http 端點
_webhook_host = urlsplit(WEBHOOK_SELF_URL).hostname
if _webhook_host and _webhook_host not in ALLOWED_HOSTS and "*" not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(_webhook_host)
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_cotton",
    "rest_framework",
    "django_filters",
    "drf_spectacular",
    "drf_spectacular_sidecar",
    # foundation
    "backoffice.foundation.core",
    "backoffice.foundation.accounts",
    # platform
    "backoffice.platform.sysconfig",
    "backoffice.platform.notifications",
    "backoffice.platform.tasks",
    "backoffice.platform.ai",
    "backoffice.platform.webhooks",
    "backoffice.platform.dataio",
    # domain
    "backoffice.domain.catalog",
    "backoffice.domain.customers",
    "backoffice.domain.inventory",
    "backoffice.domain.pricing",
    "backoffice.domain.orders",
    "backoffice.domain.aftersales",
    # integration
    "backoffice.integration.flows",
    "backoffice.integration.crm",
    "backoffice.integration.reporting",
    "backoffice.integration.demo",
    # interfaces
    "backoffice.interfaces.web.shared",
    "backoffice.interfaces.web.portal",
    "backoffice.interfaces.web.console",
    "backoffice.interfaces.web.superadmin",
    "backoffice.interfaces.api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "backoffice.foundation.core.middleware.RequestContextMiddleware",
    "backoffice.foundation.accounts.middleware.RealmSessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "backoffice.foundation.accounts.middleware.DeviceSessionMiddleware",
    "backoffice.foundation.accounts.middleware.TwoFactorRequiredMiddleware",
    "backoffice.interfaces.web.shared.middleware.AIKeyMiddleware",
    "backoffice.interfaces.api.deprecation.ApiDeprecationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "backoffice.interfaces.web.shared.middleware.HtmxErrorMiddleware",
    "backoffice.interfaces.web.shared.middleware.FeatureGateMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [WEB_DIR / "templates"],
        "APP_DIRS": False,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "backoffice.interfaces.web.shared.context.shell",
            ],
            "loaders": [
                (
                    "django.template.loaders.cached.Loader",
                    [
                        "django_cotton.cotton_loader.Loader",
                        "django.template.loaders.filesystem.Loader",
                        "django.template.loaders.app_directories.Loader",
                    ],
                )
            ],
            "builtins": [
                "django_cotton.templatetags.cotton",
                "backoffice.interfaces.web.shared.templatetags.backoffice",
            ],
        },
    }
]

DATABASES = {
    "default": dj_database_url.config(
        default="postgres://postgres:postgres@localhost:5432/backoffice",
        conn_max_age=int(os.environ.get("DB_CONN_MAX_AGE", "60")),
    )
}
# Neon 等走 PgBouncer（transaction pooling）的連線池：關掉伺服器端 cursor
DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = env_bool("DB_DISABLE_SERVER_SIDE_CURSORS", False)

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
        "KEY_PREFIX": "bo",
    }
}

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]
LOGIN_URL = "/accounts/login/"
PASSWORD_RESET_TIMEOUT = 30 * 60  # 忘記密碼的連結 30 分鐘內有效
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
# 雙重驗證：哪些入口一定要啟用（逗號分隔，例如 "superadmin,console"）；示範站（DEMO_MODE）一律不強制
TWO_FACTOR_REQUIRED = {x for x in os.environ.get("TWO_FACTOR_REQUIRED", "").split(",") if x.strip()}
# 加密 TOTP 密鑰的 Fernet 金鑰；沒設就由 SECRET_KEY 導出（換 SECRET_KEY 會讓已啟用的雙重驗證失效）
TWO_FACTOR_KEY = os.environ.get("TWO_FACTOR_KEY", "")
# 個資欄位加密（foundation/core/crypto.py）：逗號分隔，第一把用來加密，每一把都能解密；輪替時新金鑰放第一位
# 再跑 manage.py rotate_field_keys。沒設就由 SECRET_KEY 導出（正式環境會被 system check 擋下）。
FIELD_ENCRYPTION_KEYS = [k for k in os.environ.get("FIELD_ENCRYPTION_KEYS", "").split(",") if k.strip()]
# 手機雜湊（HMAC）的金鑰，和加密金鑰分開；換了要重算所有 phone_hash（rotate_field_keys --rehash）
FIELD_HASH_KEY = os.environ.get("FIELD_HASH_KEY", "")
# 閒置多久自動登出（秒），依入口；沒列的入口只看 SESSION_COOKIE_AGE（預設 2 週）
SESSION_IDLE_TIMEOUT = {"console": 8 * 60 * 60, "superadmin": 60 * 60}

LANGUAGE_CODE = "zh-hant"
# ai-svc（FastAPI）的位址。沒設就在同一個程序裡跑假模型（測試與本機預設）。
AI_SVC_URL = os.environ.get("AI_SVC_URL", "")

TIME_ZONE = "Asia/Taipei"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [WEB_DIR / "static"]
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", BASE_DIR / "media"))
# 文件站（mkdocs build 的輸出），由 /docs/ 提供；見 docs/guides/writing-docs.md
DOCS_SITE_DIR = Path(os.environ.get("DOCS_SITE_DIR", BASE_DIR / "site"))
# 任務的完整日誌（gzip 分段）。不放在 MEDIA_ROOT 底下，開發模式也不會被 /media/ 直接公開；
# 下載一律經過任務中心的 view 檢查權限。
# 正式環境可以換成 S3／R2 的 storage backend（見 docs/architecture/task-logs.md）。
TASK_LOG_ROOT = Path(os.environ.get("TASK_LOG_ROOT", BASE_DIR / "var"))
TASKLOG_STORAGE = {
    "BACKEND": "django.core.files.storage.FileSystemStorage",
    "OPTIONS": {"location": TASK_LOG_ROOT},
}
# 執行中的即時尾段放哪：redis（REDIS_URL）或 memory（同一個程序內，測試用）
TASK_LOG_LIVE_BACKEND = os.environ.get("TASK_LOG_LIVE_BACKEND", "redis")
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    "tasklogs": TASKLOG_STORAGE,
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "noreply@example.com")
MAILERS = {
    "default": {"BACKEND": os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")}
}

# broker：沒設 CELERY_BROKER_URL 就用 Redis；設成 amqp(s):// 就走 RabbitMQ（例如 CloudAMQP 免費方案）。
# Redis 不管 broker 是誰都要留著：快取、non_reentrant 鎖、session 都用它。
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL") or REDIS_URL
CELERY_RESULT_BACKEND = None
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
if CELERY_BROKER_URL.startswith(("amqp://", "amqps://")):
    # 免費方案限連線數與每月訊息數：每個程序的連線池最多 2 條、不送任務事件。
    # 只開 1 條會卡死：送任務的 producer 會一直佔著那條，取消任務（revoke 廣播）再要一條時就永遠等不到。
    # worker 啟動時另外關 gossip、mingle、heartbeat（見 docker/entrypoint.sh）。
    CELERY_BROKER_POOL_LIMIT = int(os.environ.get("CELERY_BROKER_POOL_LIMIT", "2"))
    CELERY_BROKER_HEARTBEAT = int(os.environ.get("CELERY_BROKER_HEARTBEAT", "60"))
    CELERY_WORKER_SEND_TASK_EVENTS = False
    CELERY_TASK_SEND_SENT_EVENT = False
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_TASK_ALWAYS_EAGER", False)
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TIMEZONE = TIME_ZONE

# system check 與資源目錄只看這些模組裡的 view
BACKOFFICE_VIEW_MODULES = ["backoffice."]
# 後台會自動掛上這些套件底下每個子套件的 urls.py（新模組不用改後台 URL 設定）
CONSOLE_PAGE_PACKAGES = ["backoffice.interfaces.web.console.pages"]

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {"class": "logging.StreamHandler"},
        # 伺服器錯誤另外記一份到 Redis，超管的「錯誤紀錄」頁看得到（免費主機看 log 不方便）
        "recent_errors": {
            "class": "backoffice.foundation.core.errorlog.RecentErrorsHandler",
            "level": "ERROR",
        },
    },
    "root": {"handlers": ["console", "recent_errors"], "level": os.environ.get("LOG_LEVEL", "INFO")},
    # httpx 每個請求都印一行 INFO，呼叫 ai-svc 時太吵
    "loggers": {"httpx": {"level": "WARNING"}, "httpcore": {"level": "WARNING"}},
}

# 前面有幾層可信的反向代理（見 backoffice/foundation/core/net.py）。
# Render（會設 RENDER=true）前面是 Cloudflare 再到 Render 的負載平衡，X-Forwarded-For 是
# 「用戶端, Cloudflare 節點, 10.x 內網」。client_ip() 先拿掉最右邊的內網位址，再從右數第 2 段。
TRUSTED_PROXY_COUNT = int(os.environ.get("TRUSTED_PROXY_COUNT", "2" if os.environ.get("RENDER") else "0"))

REST_FRAMEWORK = {
    "NUM_PROXIES": TRUSTED_PROXY_COUNT or None,
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "backoffice.interfaces.api.auth.PATAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["backoffice.interfaces.api.permissions.HasPerm"],
    "DEFAULT_PAGINATION_CLASS": "backoffice.interfaces.api.pagination.Page",
    "DEFAULT_THROTTLE_CLASSES": [
        "backoffice.interfaces.api.throttling.AnonThrottle",
        "backoffice.interfaces.api.throttling.UserThrottle",
        "backoffice.interfaces.api.throttling.WriteThrottle",
        "backoffice.interfaces.api.throttling.HeavyThrottle",
    ],
    "DEFAULT_SCHEMA_CLASS": "backoffice.interfaces.api.schema.BackofficeAutoSchema",
    "EXCEPTION_HANDLER": "backoffice.interfaces.api.exceptions.handler",
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
        "rest_framework.renderers.BrowsableAPIRenderer",
    ],
    "UNAUTHENTICATED_USER": "django.contrib.auth.models.AnonymousUser",
    "UNICODE_JSON": True,
}
SPECTACULAR_SETTINGS = {
    "TITLE": "晴木選物 後台 API",
    "DESCRIPTION": (
        "Django + htmx 後台模板的 REST API（第 1 期售後、第 2 期庫存）。"
        "認證：同站 session，或 `Authorization: Bearer bo_pat_…`。"
        "每個操作的 `x-permission` 寫出需要的權限碼；有效權限 = 角色的碼 ∩ 權杖 scope。"
        "錯誤一律 application/problem+json。"
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "COMPONENT_SPLIT_REQUEST": True,
    "SCHEMA_PATH_PREFIX": "/api/v1",
    "SERVERS": [{"url": "/api/v1"}],
    "SCHEMA_PATH_PREFIX_TRIM": True,
    "ENUM_NAME_OVERRIDES": {
        "TicketTypeEnum": "backoffice.domain.aftersales.models.Ticket.Type",
        "TicketSubReasonEnum": "backoffice.domain.aftersales.models.Ticket.SubReason",
        "TicketStatusEnum": "backoffice.domain.aftersales.models.Ticket.Status",
        "OrderStatusEnum": "backoffice.domain.orders.models.Order.Status",
        "SkuStatusEnum": "backoffice.domain.catalog.models.SKU.Status",
        "StockMovementTypeEnum": "backoffice.domain.inventory.models.StockMovement.Type",
        "StockMovementReasonEnum": "backoffice.domain.inventory.models.StockMovement.Reason",
        "PurchaseOrderStatusEnum": "backoffice.domain.inventory.models.PurchaseOrder.Status",
        "WarehouseKindEnum": "backoffice.domain.inventory.models.Warehouse.Kind",
        "ReturnReceiptStatusEnum": "backoffice.domain.inventory.models.ReturnReceipt.Status",
        "PriceRuleStatusEnum": "backoffice.domain.pricing.models.PriceRule.Status",
        "PriceRuleKindEnum": "backoffice.domain.pricing.models.PriceRule.Kind",
        "InteractionKindEnum": "backoffice.domain.customers.models.Interaction.Kind",
    },
}
