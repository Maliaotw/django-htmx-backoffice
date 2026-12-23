---
summary: Docker 映像、各種啟動角色、Render 與 Neon 免費方案部署、每日重置與 CI
kind: explanation
status: stable
updated: 2026-12-22
audience: operator
---

# 部署

一個 Docker 映像檔跑所有角色（web、Celery worker、beat）。公開示範站部署在 Render 免費網站服務，
Redis 用 Render Key Value，PostgreSQL 用 Neon 免費方案。本機與 CI 用 `docker-compose.yml`（見 [development.md](../guides/development.md)）。

## 映像檔（`Dockerfile`）

分三個階段：

1. `css` 階段（`debian:bookworm-slim`）：裝 `curl`，跑 `scripts/build-css.sh`，用 Tailwind standalone CLI 與 DaisyUI 編譯
   `backoffice/interfaces/web/static/css/app.css`。不需要 Node。
2. `docs` 階段（`python:3.13-slim-bookworm`）：`uv sync --frozen --only-group docs` 只裝 Material for MkDocs，
   跑 `mkdocs build --strict` 產生文件站。Render 建置時傳進來的 `RENDER_GIT_COMMIT` 當成文件的版本號。
   壞連結或 front-matter 缺欄位都會讓映像建置失敗（見 [寫文件](../guides/writing-docs.md)）。
3. 主階段（`python:3.13-slim-bookworm`）：
   - 環境變數：`PYTHONDONTWRITEBYTECODE=1`、`PYTHONUNBUFFERED=1`、`UV_COMPILE_BYTECODE=1`、`UV_LINK_MODE=copy`、
     `UV_PROJECT_ENVIRONMENT=/opt/venv`、`PATH` 加上 `/opt/venv/bin`、`DJANGO_SETTINGS_MODULE=config.settings.prod`。
   - `pip install "uv>=0.11,<0.12"`，先複製 `pyproject.toml` 與 `uv.lock` 跑 `uv sync --frozen --no-dev --no-install-project`，再複製程式碼。
   - 從 `css` 階段拿編譯好的 CSS，從 `docs` 階段拿文件站放到 `/app/site`（`DOCS_SITE_DIR`），由 Django 在 `/docs/` 提供。
   - 用 `SECRET_KEY=build-only DATABASE_URL=sqlite:///tmp/build.sqlite3` 跑 `collectstatic`。static 由 WhiteNoise 提供
     （`STORAGES["staticfiles"]` 是 `CompressedManifestStaticFilesStorage`）。
   - 建 uid 1000 的 `app` 使用者，以它執行；`/app/media` 屬於它。
   - `EXPOSE 8000`，`ENTRYPOINT ["/app/docker/entrypoint.sh"]`，`CMD ["web"]`。

`.dockerignore` 排除 `.git`、`.venv`、`.bin`、`.env`、`media`、`staticfiles`、本機建置的 `site` 與各種快取。

## 角色（`docker/entrypoint.sh`）

第一個參數決定角色。`prepare()` 先跑 `migrate --noinput`；`DEMO_MODE` 是 `1` 或 `true` 時再跑
`seed_demo --if-stale "${DEMO_STALE_HOURS:-20}" --customers "${DEMO_CUSTOMERS:-2000}"`。

| 參數 | 做什麼 |
| --- | --- |
| `web`（預設） | `prepare`，然後 `gunicorn config.wsgi:application`，綁 `0.0.0.0:${PORT:-8000}`，`--workers ${WEB_CONCURRENCY:-3}`，`--forwarded-allow-ips "*"` |
| `all-in-one` | `prepare`，然後 `honcho -f Procfile.all-in-one start`，web、worker、beat 在同一個容器 |
| `worker` | `celery -A config worker -l info --concurrency ${WORKER_CONCURRENCY:-2}`，不跑 `prepare` |
| `beat` | `celery -A config beat -l info -S backoffice.platform.tasks.schedule:SettingsScheduler --schedule /tmp/celerybeat-schedule`，不跑 `prepare` |
| 其他 | `exec "$@"`，例如 `docker compose run web python manage.py shell` |

`SettingsScheduler` 在 beat 啟動時從系統設定組出週期任務的排程，所以改了排程相關的設定要重啟 beat。

### `Procfile.all-in-one`

給 Render 免費方案用，因為只有一個網站服務：

| 行程 | 指令 |
| --- | --- |
| `web` | `gunicorn config.wsgi:application`，`--workers 1 --worker-class gthread --threads ${WEB_THREADS:-4}`，`--max-requests ${WEB_MAX_REQUESTS:-1000} --max-requests-jitter 100`（不讀 `WEB_CONCURRENCY`） |
| `worker` | `celery -A config worker -B --scheduler backoffice.platform.tasks.schedule:SettingsScheduler`，`--concurrency ${WORKER_CONCURRENCY:-1}`、`--max-memory-per-child ${WORKER_MAX_MEMORY_KB:-153600}`，加上 `--without-gossip --without-mingle --without-heartbeat` |

beat 以 `-B` 嵌在 worker 裡，沒有獨立的 beat 行程。

## Render（`render.yaml`）

Render Blueprint 定義兩個服務，都在 `singapore`、`plan: free`：

- `django-htmx-backoffice`：`type: web`、`runtime: docker`，`dockerCommand: /app/docker/entrypoint.sh all-in-one`，
  `healthCheckPath: /accounts/login/`。
- `backoffice-redis`：`type: keyvalue`，`maxmemoryPolicy: noeviction`，`ipAllowList: []`。

網站服務的環境變數：

| 變數 | 值 | 說明 |
| --- | --- | --- |
| `DATABASE_URL` | `sync: false` | 建立 Blueprint 時自己貼上 Neon 的連線字串 |
| `REDIS_URL` | `fromService` 取 `backoffice-redis` 的 `connectionString` | 快取、鎖；沒設 `CELERY_BROKER_URL` 時也當 Celery broker |
| `CELERY_BROKER_URL` | `sync: false`，可留空 | 貼上 CloudAMQP 的 `amqps://` 網址後，背景任務改走 RabbitMQ；留空就用 Redis |
| `SECRET_KEY` | `generateValue: true` | Render 產生 |
| `ENVIRONMENT` | `demo` | 公開示範站；註冊每日重置排程 |
| `DEMO_MODE` | `"1"` | 一鍵登入，開機時灌示範資料 |
| `DEMO_READONLY` | 不設（跟著 `DEMO_MODE`） | 公開示範站唯讀：功能開關、系統設定、角色與人員只能看 |
| `ALLOWED_HOSTS` | `.onrender.com` | |
| `CSRF_TRUSTED_ORIGINS` | `https://*.onrender.com` | |
| `DB_CONN_MAX_AGE` | `"0"` | 每個請求重新連線 |
| `DB_DISABLE_SERVER_SIDE_CURSORS` | `"1"` | Neon 走 PgBouncer transaction pooling，要關掉伺服器端 cursor（`config/settings/base.py` 的註解） |
| `WORKER_CONCURRENCY` | `"1"` | Celery 併發數 |

`render.yaml` 沒有設定 `SECURE_COOKIES`，所以 `prod.py` 用預設的 `True`。

`TRUSTED_PROXY_COUNT`（前面有幾層可信的反向代理）不用設：Render 會自動帶 `RENDER=true`，設定檔就當成 2 層。
Render 的請求先經過 Cloudflare 再到 Render 的負載平衡，`X-Forwarded-For` 是「用戶端, Cloudflare 節點, 10.x 內網位址」：
`client_ip()`（`foundation/core/net.py`）先跳過最右邊連續的內網位址，再從右邊數第 2 段，就是用戶端 IP。
登入防護、API 限流、稽核、登入裝置的 IP 都用它。只設 1 層的話，大家會被當成同一個 Cloudflare 節點（2026-12-23 示範站實測發現）。
自己架在別的代理後面時，依實際層數設這個環境變數；直接對外（沒有代理）設 0。

雙重驗證：`TWO_FACTOR_REQUIRED` 設成要強制啟用的入口（例如 `superadmin` 或 `superadmin,console`），示範站不設也不會生效；
`TWO_FACTOR_KEY` 是加密 TOTP 密鑰的 Fernet 金鑰（`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`），
沒設就由 `SECRET_KEY` 導出。

個資欄位加密：`FIELD_ENCRYPTION_KEYS`（逗號分隔，第一把加密、每一把都能解密）和 `FIELD_HASH_KEY`（手機雜湊）各設一把長亂數字串
（`python -c "import secrets; print(secrets.token_urlsafe(48))"`），兩把不要一樣。正式環境（`ENVIRONMENT=prod`）沒設會被 system check 擋下；
示範站沒設，由 `SECRET_KEY` 導出。共用同一個資料庫的程序（web、worker、beat、另一個容器）金鑰必須一樣，否則讀到別人寫的資料會解不開。換金鑰的步驟見「架構 → 權限設計 → 個資欄位加密」。

`EMAIL_BACKEND` 沒設，信件（通知、忘記密碼）只印在主控台。示範站刻意不接寄信服務：示範帳號的重設密碼連結直接顯示在畫面上。
正式環境要真的寄信時，在 `config/settings` 的 `MAILERS["default"]` 換成 SMTP 或寄信服務的 backend 並加上帳號設定，
`DEFAULT_FROM_EMAIL` 設成寄件人。

### Neon PostgreSQL

`render.yaml` 開頭的註解說明為什麼不用 Render 的資料庫：Render 的免費 Postgres 30 天後會刪除，所以資料庫用 Neon 免費方案。
Neon 那邊沒有設定檔；連線字串在 Render 建立服務時手動貼到 `DATABASE_URL`。

### 改用 RabbitMQ（CloudAMQP 免費方案）

背景任務的佇列可以從 Redis 換成 RabbitMQ。示範站要換的話，有兩步要由帳號擁有者自己做：

1. 到 [CloudAMQP](https://www.cloudamqp.com/) 註冊，建立免費的 Little Lemur 方案，地區選 Singapore 或 Tokyo（離 Render 的 `singapore` 近）。
2. 在實例的 Details 頁複製 AMQP URL（`amqps://` 開頭），貼到 Render 網站服務的環境變數 `CELERY_BROKER_URL`，儲存後 Render 會重新部署。

部署完成後，Render 的 log 裡 worker 會印出 `Connected to amqps://...`。要換回 Redis，把 `CELERY_BROKER_URL` 清空再部署一次。
換 broker 的當下還在佇列裡的任務會遺失：開機時的 `recover_tasks` 和每 15 分鐘的 `tasks.recover_stale` 會把它們標成失敗，任務中心可以按重試。

免費方案的限制以 CloudAMQP 網站上的說明為準（連線數與每月訊息數有上限），所以設定上每個程序最多開 2 條連線、不送任務事件，
worker 關掉 gossip、mingle、heartbeat（見[任務中心的佇列](../architecture/platform.md#broker)）。

## 示範站的資料

### `DEMO_MODE` 與 `ENVIRONMENT`

- `DEMO_MODE` 決定登入頁要不要顯示一鍵登入、`entrypoint.sh` 開機時要不要灌資料，以及 `/console/api/` 要不要顯示公開權杖。
- `DEMO_READONLY`（預設跟著 `DEMO_MODE`）開著時，`authorize()` 對 `sysconfig.setting.edit`、`accounts.role.edit`、
  `accounts.user.edit` 丟 `DemoReadOnly`：這三個碼改的是所有訪客共用的設定，一個訪客關掉功能，下一位看到的就是壞掉的站。
  畫面跳說明 Toast（整頁請求回 403 頁），API 回 `demo_read_only`；業務操作與「重置示範資料」不受影響。
  `docker-compose.yml` 設 `DEMO_READONLY=0`，本機與 CI 的 e2e 照樣能改設定。
- `ENVIRONMENT=prod` 時：`seed_demo` 丟 `CommandError`，`backoffice/integration/demo/reset.py` 的 `_check_env` 丟 `NotAllowed`，
  system check `backoffice.E004` 擋下開著的 `DEMO_MODE`，API 文件頁改成要登入。
- 只有 `ENVIRONMENT=demo` 時 `backoffice/integration/demo/tasks.py` 才把 `reset_demo` 註冊成週期任務。

### `seed_demo --if-stale`

`backoffice/integration/demo/management/commands/seed_demo.py` 帶 `--if-stale HOURS` 時，先問 `reset.is_stale(hours)`。以下任一成立就清空重灌：

1. 還沒有 `DemoState`，或 `last_reset_at` 是空的。
2. 資料庫裡沒有任何客戶。
3. `DemoState.summary["seed_version"]` 不等於 `reset.py` 的 `SEED_VERSION`（目前是 `6`）。
4. 上次重灌超過 `HOURS` 小時。

都不成立時只跑 `org.seed_org()`：同步部門、角色、帳號與角色的權限碼，不動業務資料。

`SEED_VERSION` 的用途寫在 `reset.py`：示範資料的形狀改了（新模組、新欄位）就加 1，部署後開機時會發現版本不同而重灌，不用等隔天清晨。

### 每日重置

- 任務 `demo.reset`（`reset_demo`）在系統設定 `demo.reset_hour`（預設 4）整點跑，時區是 `CELERY_TIMEZONE`（`Asia/Taipei`）。
- 它刻意不用 `TrackedTask`，因為重置會清空任務中心的 `TaskRun`；結果寫在 `DemoState.summary`。
- 不是示範站、而且不是手動觸發時直接略過；正式環境一律不跑。
- 超管可以在 `/superadmin/demo/` 手動重置（`DemoDataView`），10 分鐘內只能按一次（`cache.add("bo:demo:reset-lock", ...)`），並寫一筆稽核。
- 重置的內容與重灌後的資料見 [demo.md](../getting-started/demo.md)。

## 免費方案的限制

以下是程式與文件裡寫到的限制：

- 網站閒置 15 分鐘會休眠，第一次打開要等 1 分鐘左右（`README.md`）。
- 網站休眠時背景任務也會停（`docker/entrypoint.sh` 的 `all-in-one` 註解），所以清晨 4 點的重置可能錯過。
- 重置示範資料是一個大交易，提交的那一刻舊資料整批換掉：正在讀舊網址的頁面會找不到資料。重置期間與完成後 90 秒內，
  `HtmxErrorMiddleware` 把這種 `ObjectDoesNotExist` 改回 503 說明頁「示範資料正在重置」（`Retry-After: 30`，頁面自己重新整理），
  其他時候照常是 500 並進錯誤紀錄。旗標是快取的 `bo:demo:resetting`（`integration/demo/reset.py` 的 `reset_in_progress()`）。
  補救方式是開機時的 `seed_demo --if-stale 20`：資料超過 20 小時就重灌（系統設定 `demo.reset_hour` 的說明也寫了這點）。
- 記憶體有限（免費網站服務 512 MB，超過會被 Render 整個重啟）：容器裡有 gunicorn、Celery worker（含 beat）與 ai-svc。
  一次匯入的列數上限 `dataio.import_max_rows` 預設 500（說明寫「免費主機的記憶體有限」）。見下方「記憶體預算」。
- `render.yaml` 沒有掛磁碟，上傳檔與任務結果檔寫在容器內的 `MEDIA_ROOT`。

### 記憶體預算

最吃記憶體的時候是 Celery 重置示範資料（每日排程或超管手動）：重置在 Celery 的子程序裡重灌全部資料，
同時網站還在服務。2026-12-22 在本機用同一份 `Procfile.all-in-one` 量（各程序 PSS 加總，共用分頁只算一次）：

| 情境 | 改前（2 個 gunicorn worker） | 改後 |
| --- | --- | --- |
| 開機閒置 | 375 MB | 312 MB |
| 店長 4 條連線瀏覽 | 430 MB | 349 MB |
| 瀏覽中重置示範資料（高峰） | 600 MB | 456 MB |
| 重置完成後 | 587 MB | 372 MB |

改了三件事：

- gunicorn 只開 1 個 worker（每個 worker 載入整個 Django 約 70 MB），用 4 個執行緒（gthread）處理同時進來的請求；
  `--max-requests` 讓 worker 每處理約 1,000 個請求換新，記憶體不會越用越多。
- Celery 子程序 `--max-memory-per-child`：任務做完時子程序超過 150 MB 就換一個新的，重置吃掉的記憶體會還回來
  （改前重置完一直停在約 190 MB）。
- 重置的工單階段只載入訂單行的 id（約 7,700 筆），抽中的那筆才查出來，不再整批載入模型，重灌高峰從 216 MB 降到 151 MB。

CI 的單一容器檢查用 `docker run --memory 512m --memory-swap 512m` 起容器，跑 `scripts/memory_probe.py`
（店長瀏覽、超管手動重置），再用 `scripts/process_memory.py --fail-on-oom` 確認沒有被 OOM 砍過程序。
在 Render 上，記憶體超量時 Render 會寄信通知並重啟服務。

## CI（`.github/workflows/ci.yml`）

觸發條件：push 到 `main`，以及所有 pull request。三個 job 平行跑：

| job | 內容 |
| --- | --- |
| `test` | 起 `postgres:17-alpine` 與 `redis:7-alpine` service（broker 用 Redis）；`uv sync --frozen`；ruff、lint-imports、`check --fail-level WARNING`、`makemigrations --check --dry-run`、`permissions_lock --check`、`docs/openapi.json` 比對、`docs_catalog --check`、文件站嚴格建置、`pytest` |
| `image` | `docker build -t django-htmx-backoffice:ci .`（含 CSS 編譯與 collectstatic） |
| `e2e` | docker compose 起整套服務跑 Playwright；再用 `all-in-one` 模式起一個容器撐 30 秒；上傳截圖與 log（細節見 [testing.md](../guides/testing.md)） |

`e2e` job 需要 `contents: write`，因為 PR 時會把截圖強制推到 `e2e-evidence` 分支。

另一個 workflow `.github/workflows/uci-sample.yml`（「產生 UCI 購買行為抽樣檔」）：手動觸發，或非 `main` 分支改了
`scripts/build_uci_sample.py` 或這個 workflow 時，下載 UCI Online Retail II，跑抽樣腳本產生
`backoffice/integration/demo/fixtures/uci_sample.csv.gz`，有變更就 commit 回同一個分支。
