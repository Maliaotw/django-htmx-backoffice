from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.utils import timezone

from backoffice.foundation.core.ids import uuid7
from backoffice.foundation.core.models import TimeStampedModel
from backoffice.foundation.core.registry import CONSOLE, IDENTITIES, PORTAL, SUPERADMIN


class Department(TimeStampedModel):
    """部門樹。path 是從根到自己的 id 串，用來快速找「本部門與下層」。"""

    name = models.CharField("名稱", max_length=100)
    code = models.SlugField("代碼", max_length=50, unique=True)
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="children",
        verbose_name="上層部門",
    )
    manager = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="主管",
    )
    path = models.CharField(max_length=500, editable=False, db_index=True, default="/")
    sort_order = models.PositiveIntegerField("排序", default=0)

    class Meta:
        ordering = ["path", "sort_order", "name"]
        verbose_name = "部門"

    def __str__(self):
        return self.name

    @property
    def depth(self) -> int:
        return self.path.strip("/").count("/")

    def save(self, *args, **kwargs):
        parent_path = self.parent.path if self.parent_id else "/"
        self.path = f"{parent_path}{self.code}/"
        super().save(*args, **kwargs)


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email, password=None, **extra):
        if not email:
            raise ValueError("Email 必填")
        user = self.model(email=self.normalize_email(email).lower(), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra):
        extra["kind"] = User.Kind.SUPERADMIN
        return self.create_user(email, password, **extra)


class User(AbstractBaseUser):
    """一個帳號只屬於一種身分：顧客、員工、超級管理員，三者的入口與 session 分開。"""

    class Kind(models.TextChoices):
        CUSTOMER = "customer", "顧客"
        STAFF = "staff", "員工"
        SUPERADMIN = "superadmin", "超級管理員"

    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)
    email = models.EmailField("Email", unique=True)
    name = models.CharField("姓名", max_length=100)
    kind = models.CharField("身分", max_length=20, choices=Kind.choices, default=Kind.STAFF)
    department = models.ForeignKey(
        Department,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="members",
        verbose_name="部門",
    )
    roles = models.ManyToManyField("accounts.Role", blank=True, related_name="users", verbose_name="角色")
    is_active = models.BooleanField("啟用", default=True)
    theme = models.CharField(
        "主題",
        max_length=10,
        default="system",
        choices=[("system", "跟隨系統"), ("light", "亮色"), ("dark", "暗色")],
    )
    date_joined = models.DateTimeField("加入時間", default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["name"]

    class Meta:
        ordering = ["name"]
        verbose_name = "使用者"

    def __str__(self):
        return self.name or self.email

    @property
    def identity(self) -> str:
        return {
            self.Kind.CUSTOMER: PORTAL,
            self.Kind.STAFF: CONSOLE,
            self.Kind.SUPERADMIN: SUPERADMIN,
        }[self.kind]

    @property
    def is_superadmin(self) -> bool:
        return self.kind == self.Kind.SUPERADMIN

    # Django 部分程式（例如 template 的 user 檢查）會讀這兩個屬性；本專案不用 Django admin。
    @property
    def is_staff(self) -> bool:
        return False

    @property
    def is_superuser(self) -> bool:
        return False


class Permission(models.Model):
    """權限碼的資料庫鏡像。由程式宣告、啟動時同步；這裡不能新增碼，只能被角色勾選。"""

    code = models.CharField("權限碼", max_length=100, primary_key=True)
    name = models.CharField("名稱", max_length=100)
    identity = models.CharField("身分", max_length=20, choices=list(IDENTITIES.items()), default=CONSOLE)
    sensitive = models.BooleanField("敏感", default=False)
    description = models.TextField("說明", blank=True)
    deprecated = models.BooleanField("已停用", default=False)

    class Meta:
        ordering = ["code"]
        verbose_name = "權限碼"

    def __str__(self):
        return self.code

    @property
    def category(self) -> str:
        return self.code.split(".")[0]

    @property
    def feature(self) -> str:
        return self.code.split(".")[1]


class Role(TimeStampedModel):
    class Scope(models.TextChoices):
        OWN_DEPT = "own_dept", "只看本部門"
        DEPT_TREE = "dept_tree", "本部門與下層"
        ALL = "all", "全部"

    name = models.CharField("名稱", max_length=100, unique=True)
    key = models.SlugField("代碼", max_length=50, unique=True)
    identity = models.CharField(
        "身分",
        max_length=20,
        default=CONSOLE,
        choices=[(PORTAL, IDENTITIES[PORTAL]), (CONSOLE, IDENTITIES[CONSOLE])],
    )
    scope = models.CharField("資料範圍", max_length=20, choices=Scope.choices, default=Scope.OWN_DEPT)
    description = models.CharField("說明", max_length=200, blank=True)
    permissions = models.ManyToManyField(Permission, blank=True, related_name="roles", verbose_name="權限碼")

    class Meta:
        ordering = ["identity", "name"]
        verbose_name = "角色"

    def __str__(self):
        return self.name


class PersonalAccessToken(TimeStampedModel):
    """個人存取權杖：只存 SHA-256 雜湊和前 8 碼。有效權限 = 使用者角色的碼 ∩ 權杖 scope。"""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="tokens", verbose_name="使用者")
    name = models.CharField("名稱", max_length=100)
    prefix = models.CharField("前 8 碼", max_length=8, db_index=True)
    token_hash = models.CharField(max_length=64, unique=True)
    scopes = models.JSONField("scope", default=list)
    expires_at = models.DateTimeField("到期")
    last_used_at = models.DateTimeField("最後使用", null=True, blank=True)
    last_used_ip = models.GenericIPAddressField("最後使用 IP", null=True, blank=True)
    revoked_at = models.DateTimeField("撤銷時間", null=True, blank=True)
    is_demo = models.BooleanField("示範權杖", default=False)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "API 權杖"

    def __str__(self):
        return f"{self.name}（bo_pat_{self.prefix}…）"

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None and self.expires_at > timezone.now() and self.user.is_active


class LoginSession(TimeStampedModel):
    """一台登入中的裝置。id 放在 session 裡（不是 session key 本身，session key 才是秘密）。

    中介層每個請求檢查這一列有沒有被結束（先看快取，沒有再查資料庫），被結束就登出。
    """

    class EndReason(models.TextChoices):
        LOGOUT = "logout", "自己登出"
        REVOKED = "revoked", "從其他裝置登出"
        PASSWORD = "password", "密碼變更"
        IDLE = "idle", "閒置逾時"

    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="login_sessions", verbose_name="使用者"
    )
    realm = models.CharField("入口", max_length=20)
    user_agent = models.CharField("瀏覽器", max_length=300, blank=True)
    ip = models.GenericIPAddressField("IP", null=True, blank=True)
    last_seen_at = models.DateTimeField("最後活動", default=timezone.now)
    ended_at = models.DateTimeField("結束時間", null=True, blank=True)
    end_reason = models.CharField("結束原因", max_length=20, choices=EndReason.choices, blank=True)

    class Meta:
        ordering = ["-last_seen_at"]
        verbose_name = "登入裝置"
        indexes = [models.Index(fields=["user", "ended_at"])]

    def __str__(self):
        return f"{self.user} @ {self.realm}"


class TwoFactor(TimeStampedModel):
    """雙重驗證（TOTP）。密鑰要能還原才能算碼，所以用 Fernet 加密存；備援碼只存雜湊。"""

    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name="two_factor", verbose_name="使用者"
    )
    secret_encrypted = models.TextField("加密的密鑰")
    confirmed_at = models.DateTimeField("啟用時間", null=True, blank=True)
    last_used_step = models.BigIntegerField("最後用過的時間窗", default=0)
    backup_code_hashes = models.JSONField("備援碼雜湊", default=list)

    class Meta:
        verbose_name = "雙重驗證"

    def __str__(self):
        return f"{self.user}（{'已啟用' if self.confirmed_at else '設定中'}）"
