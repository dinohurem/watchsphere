from pydantic_settings import BaseSettings
from typing import List


class Settings(BaseSettings):
    """Application settings and configuration"""

    # Application
    APP_NAME: str = "WatchSphere"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = True
    ENVIRONMENT: str = "development"

    # API
    API_V1_PREFIX: str = "/api/v1"
    SECRET_KEY: str = "dev-secret-key-change-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 24 hours
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30  # 30 days for refresh token

    # Database
    MONGODB_URL: str = "mongodb://localhost:27017"
    MONGODB_DB_NAME: str = "watchsphere"

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # AI Services (OpenAI for AI chat)
    OPENAI_API_KEY: str = ""
    # Model used for the AI assistant and the WTS/WTB text matching and
    # verification passes. gpt-6-luna is a reasoning model: it only accepts the
    # default temperature, and its reasoning tokens count against
    # max_completion_tokens, so budgets need headroom beyond the reply itself.
    OPENAI_TEXT_MODEL: str = "gpt-6-luna"
    # Model used for the WTS/WTB image-based variant disambiguation layer.
    OPENAI_VISION_MODEL: str = "gpt-6-luna"

    # One-time codes. Email is the only delivery channel - the WhatsApp number
    # identifies the account but never receives anything, so the email
    # provider (Mailgun or Postmark, below) is the single dependency for
    # signup and passwordless login.
    EMAIL_OTP_EXPIRY_MINUTES: int = 10
    # Minimum gap between code requests for the same account.
    EMAIL_OTP_RESEND_COOLDOWN_SECONDS: int = 60

    # Monri Payments
    # No credential defaults: the merchant key also verifies payment
    # signatures, so it must never be a value that ships in the repo. Unset
    # means subscribing returns 503 and no payment can be verified.
    MONRI_MERCHANT_KEY: str = ""
    MONRI_AUTHENTICITY_TOKEN: str = ""
    MONRI_API_URL: str = "https://ipgtest.monri.com"  # Test environment
    MONRI_FORM_ENDPOINT: str = "https://ipgtest.monri.com/v2/form"
    MONRI_SUBSCRIPTION_PRICE: float = 150.0  # 150€/month
    MONRI_CURRENCY: str = "EUR"
    MONRI_DEBUG: bool = True

    # Public HTTPS base URL of this API (no path), e.g.
    # https://watchsphere-backend-production.up.railway.app. Monri posts
    # payment callbacks to <API_PUBLIC_URL>/api/v1/billing/webhook/monri; unset
    # means the callback URL from the Monri merchant settings is used.
    API_PUBLIC_URL: str = ""

    # Email. Mailgun is used when MAILGUN_API_KEY and MAILGUN_DOMAIN are set;
    # Postmark (POSTMARK_API_KEY) is then only the fallback when Mailgun
    # refuses a message, and the only provider when Mailgun is not configured.
    MAILGUN_API_KEY: str = ""
    # The sending domain verified in Mailgun, e.g. mg.watchsphere.io.
    MAILGUN_DOMAIN: str = ""
    # "eu" or "us": the region the Mailgun account and domain were created in.
    MAILGUN_REGION: str = "us"
    POSTMARK_API_KEY: str = ""
    # No default on purpose. A wrong From is rejected by Postmark and that
    # rejection is only visible in the logs, so a baked-in fallback turns a
    # forgotten variable into silently undelivered mail — or into user-facing
    # mail addressed from a dev account. Empty is checked at startup instead.
    EMAIL_FROM: str = ""
    EMAIL_FROM_NAME: str = "WatchSphere"

    # Verification
    TEST_VERIFICATION_CODE: str = "123456"  # Default test code for development

    # Checks: the WhatsApp number of the support team (digits, with country code)
    SUPPORT_WHATSAPP: str = ""

    # WhatsApp bridge (apps/whatsapp-bridge)
    # Shared secret the bridge client presents in the X-Bridge-Token header.
    # Empty means the bridge endpoints are disabled.
    WHATSAPP_BRIDGE_TOKEN: str = ""

    # Generator pipeline (generator spec §1). The Mac mini presents this key in the
    # X-Pipeline-Key header when it uploads chat exports; scheduled jobs (FX refresh,
    # daily report) use it too. Empty means those endpoints return 503.
    PIPELINE_API_KEY: str = ""
    # Extra recipients of the daily pipeline report, besides all admins.
    # Comma-separated, e.g. "po@example.com, ops@example.com".
    PIPELINE_REPORT_EXTRA_RECIPIENTS: str = ""
    # Processing pauses while the database disk is this full (percent of the cluster's disk, from
    # dbStats). Uploads are still accepted and wait in the queue. Atlas storage auto-scaling grows
    # the disk at 90 %, so this only triggers when that did not happen. 0 disables the check.
    PIPELINE_PAUSE_DISK_PERCENT: int = 95
    # Only for plans with a data quota (Flex blocks every write at 5120 MB of data plus indexes):
    # pause above this many MiB of uncompressed data plus indexes. On a dedicated cluster the disk
    # check above is the real limit (Dec 2026: 7.3 GB of data was 2.4 GB on disk, and this limit
    # would have paused a healthy cluster). 0 disables the check.
    PIPELINE_PAUSE_DATA_MB: int = 0
    # Email the admins when exports arrived but no order was created for this many
    # hours (paused worker, empty AI credit, ...). 0 disables the alert.
    PIPELINE_STALL_ALERT_HOURS: float = 2
    # While it stays stalled, repeat the email at most this often.
    PIPELINE_STALL_ALERT_REPEAT_HOURS: float = 6
    # Also alert when processing runs but falls behind: the oldest live export has waited this
    # many hours (8 Dec 2026: one of eight workers was left, the queue was 9 h behind and orders
    # were still being created, so the stall alert stayed silent). 0 disables it.
    PIPELINE_LAG_ALERT_HOURS: float = 2
    # Also alert when no export arrived for this many hours (the Mac mini stopped sending).
    PIPELINE_NO_UPLOAD_ALERT_HOURS: float = 3
    # Live uploads received within this many minutes go before the older queue, so current exports
    # show at once while a backlog drains. Older uploads of such a group become backfills (processed
    # newest first, the watermark does not skip them; the lag alert no longer counts them).
    # 0 = off: oldest first.
    PIPELINE_LIVE_FIRST_MINUTES: int = 90
    # Uploads processed at the same time (never two of the same group). Each run
    # mostly waits on the AI models; the Mac mini sends ~65 hourly exports.
    PIPELINE_WORKERS: int = 3
    # Separate processes for the CPU-bound matching loop of automatic runs. One Python process uses
    # one core; with this set, that many cores run matching while the API stays responsive.
    # 0 = run it in a thread of the web process, as before.
    PIPELINE_PARSE_PROCESSES: int = 0
    # Pipeline processes (app/services/pipeline_multi.py). 1 = the drain runs in this process, exactly
    # as before. N > 1: this process only supervises; it starts up to N child processes (spawn) while
    # uploads wait, each one drains the queue, and a child exits after PIPELINE_CHILD_IDLE_SECONDS
    # without work (nothing waiting = no child, no memory). One process uses one core (the GIL was the
    # ceiling at ~1.0-1.3 vCPU); N children use N cores. PIPELINE_WORKERS and PIPELINE_PARSE_PROCESSES
    # are TOTALS over all children (split evenly, each child gets at least 1 worker), so uploads in
    # flight, AI calls in flight (AI_REVIEW_CONCURRENCY is per upload and mode) and matching processes
    # stay what the two settings say, however many processes share them. Memory: each child is a full
    # app process (about the size of today's single process without its matching pool); size the total
    # as N x process + PIPELINE_PARSE_PROCESSES x matching process. N is capped at PIPELINE_WORKERS.
    PIPELINE_PROCESSES: int = 1
    # A pipeline child with nothing to do for this long exits (its memory goes back to the system).
    PIPELINE_CHILD_IDLE_SECONDS: int = 300
    # What this process runs (Dec 2026: the pipeline shared one event loop with the API and held
    # requests for 5-30 s):
    #   all    - API and every background job (one service, as before)
    #   api    - requests only; uploads are queued in MongoDB for the worker
    #   worker - pipeline and background jobs (expiry, audits, thumbnails, storage); polls the queue
    PROCESS_ROLE: str = "all"
    # Market stats of the codes a pipeline import touched are recomputed by one background task every
    # this many seconds (union of all workers) instead of inside each import. 0 = inside the import.
    MARKET_STATS_FLUSH_SECONDS: int = 60
    # Run that recompute in a separate process (own GIL); False = in this process.
    MARKET_STATS_RECOMPUTE_PROCESS: bool = True
    # The WS codes stored on orders (distinct over the orders collection) are cached this long.
    ORDER_SPELLINGS_CACHE_SECONDS: int = 120
    # Daily audit of the imported offers against their dealer lines (app/services/parser_audit.py)
    # Daily clean-up of duplicate live offers (offer_dedupe.collapse_duplicates), in the worker:
    #   off      - nothing runs (default)
    #   dry_run  - counts and samples are logged, nothing changes
    #   apply    - older duplicates are set to expired + superseded_by (reversible, nothing is deleted)
    OFFER_COLLAPSE_MODE: str = "off"
    OFFER_COLLAPSE_HOUR_UTC: int = 4
    PARSER_AUDIT_ENABLED: bool = True
    PARSER_AUDIT_HOUR_UTC: int = 6
    PARSER_AUDIT_HOURS: float = 24
    # After the audit: correct flagged offers when audit and current parser agree (app/services/audit_autofix.py)
    #   off | dry_run (proposals in the audit email, nothing changes) | apply
    PARSER_AUDIT_AUTOFIX_MODE: str = "dry_run"
    # More corrections than this in one run: nothing is written, a person looks first
    PARSER_AUDIT_AUTOFIX_MAX: int = 100
    # Uploaded exports and approval images go to Firebase Storage instead of MongoDB (the media
    # zips filled the 5 GB Atlas plan and paused processing). False keeps them in GridFS.
    PIPELINE_FILES_IN_FIREBASE: bool = True
    # Claude API for the needs-review pass (generator spec §1.5). Empty → every
    # needs-review row goes to the approval page's "Unsure" tab.
    ANTHROPIC_API_KEY: str = ""
    ANTHROPIC_REVIEW_MODEL: str = "claude-opus-5-5"
    # Which provider reviews the needs-review rows: "openai" (default) or "anthropic". When the
    # chosen one is out of credit and the other has a key, the other takes over for that batch.
    AI_REVIEW_PROVIDER: str = "openai"
    OPENAI_REVIEW_MODEL: str = "gpt-6-sol"
    # Cheap model that screens every review row first (OpenAI only; empty disables). Rows it is not
    # sure about go to Unsure without a gpt-6-sol call; a row it is sure about is matched only when
    # OPENAI_REVIEW_MODEL independently picks the same watch (ai_review._review_with).
    AI_REVIEW_SCREEN_MODEL: str = "gpt-6-luna"
    # Independent review passes per batch; a row counts as sure only when every pass agrees.
    AI_REVIEW_PASSES: int = 2
    # Review batches in flight at once per upload (OpenAI rate limits are the ceiling). At 8,
    # an export with 450 review rows took 4 rounds of slow gpt-6-sol calls and the queue fell
    # behind the ~65 hourly exports (Dec 2026).
    AI_REVIEW_CONCURRENCY: int = 16
    # Hard daily cap on OpenAI/Claude spend in USD (UTC day); 0 disables. Once today's recorded
    # spend reaches it the review sends the remaining rows to Unsure and verification, matching
    # and image analysis behave as when the AI is unavailable. The pipeline itself never pauses
    # for it (app/services/ai_budget.py). Overshoot is a few in-flight batches.
    AI_DAILY_BUDGET_USD: float = 15.0
    # Share of that budget the AI review (the expensive step) may use, released evenly over the UTC
    # day, so verification, matching and image analysis keep AI the whole day (ai_budget.allowed).
    AI_REVIEW_BUDGET_SHARE: float = 0.6
    # A repost refreshes a live offer's post time at most this often. Dealers repost the same stock
    # list hourly in many groups; an offer lives 10 days, so refreshing it every hour only costs
    # writes (about a million order updates a day). Expired offers always come back on a repost.
    REPOST_REFRESH_MIN_HOURS: float = 6
    # A repost of a line read by an older parser revision (app/services/parser_rev.py) is read again
    # once, so parser fixes reach the offers dealers keep reposting. Off: only a price or year the
    # line no longer writes triggers a re-read.
    REPOST_REREAD_ON_PARSER_CHANGE: bool = True
    # USD per million tokens, {model: {"in": .., "out": ..}}, used only to turn the usage the APIs
    # report into dollars for the budget. THESE DEFAULTS ARE ASSUMPTIONS: check them against the
    # OpenAI price list and override via the AI_PRICES_PER_MTOK env var (JSON). A model that is not
    # listed is priced as the most expensive listed one, so the budget errs on the safe side.
    AI_PRICES_PER_MTOK: dict = {
        "gpt-6-sol": {"in": 2.0, "out": 10.0},
        "gpt-6-luna": {"in": 0.10, "out": 0.50},
    }
    # Cached prompt tokens are billed at this share of the input price.
    AI_CACHED_INPUT_RATIO: float = 0.1
    # Public web app URL, used for links in admin emails (approval page).
    WEB_APP_URL: str = "https://watchsphere.io"

    # CORS
    ALLOWED_ORIGINS: str = "http://localhost:5177,http://localhost:8081"

    # File Upload
    MAX_UPLOAD_SIZE: int = 10485760  # 10MB
    UPLOAD_DIR: str = "./uploads"

    # Firebase
    FIREBASE_SERVICE_ACCOUNT_PATH: str = ""
    FIREBASE_STORAGE_BUCKET: str = ""

    # OAuth Providers
    GOOGLE_CLIENT_ID: str = ""  # Google OAuth client ID for web/mobile
    APPLE_CLIENT_ID: str = ""  # Apple OAuth client ID (bundle ID or services ID)

    @property
    def cors_origins(self) -> List[str]:
        """Parse ALLOWED_ORIGINS string into a list"""
        return [origin.strip() for origin in self.ALLOWED_ORIGINS.split(",")]

    class Config:
        env_file = ".env"
        case_sensitive = True


settings = Settings()
