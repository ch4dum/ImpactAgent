"""Application settings, read from `.env` with pydantic-settings (backend.md §11).

Secrets are `SecretStr` on purpose: printing / logging a `Settings` object or a field never
shows the value. Code that needs the value calls `.get_secret_value()` at the point of use
(psycopg / boto3 / JWT), and nothing logs it. `.env` itself is gitignored; `.env.example`
lists the variable names only.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = REPO_ROOT / ".env"
MIN_SECRET_BYTES = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    # --- Postgres (Supabase): API and worker use separate login roles (backend.md §2.3) -------
    database_url_api: SecretStr = SecretStr("")
    database_url_worker: SecretStr = SecretStr("")
    db_role_api: str = "api_role"
    db_role_worker: str = "worker_role"
    db_pool_min: int = 1
    db_pool_max: int = 8
    db_connect_timeout: float = 15.0

    # --- Supabase Admin API (create / delete auth.users on Steam login) ----------------------
    supabase_url: str = ""
    supabase_service_role_key: SecretStr = SecretStr("")

    # --- Cloudflare R2 ----------------------------------------------------------------------
    r2_account_id: str = ""
    r2_access_key_id: SecretStr = SecretStr("")
    r2_secret_access_key: SecretStr = SecretStr("")
    r2_bucket: str = "impactagent-dev"
    r2_key_prefix: str = ""          # e.g. "test/" in automated tests; must end with "/"
    # Override for MinIO / another S3-compatible store (backend.md §11: MinIO is the local test
    # alternative). Empty = https://{account}.r2.cloudflarestorage.com.
    r2_endpoint: str = ""
    r2_region: str = "auto"
    r2_url_style: Literal["path", "vhost"] = "path"
    r2_presign_seconds: int = 900    # 15 minutes (backend.md §4)
    r2_incoming_ttl_days: int = 2    # lifecycle, backend.md §3
    r2_failed_ttl_days: int = 7

    # --- Session / Steam OpenID (backend.md §8) ---------------------------------------------
    session_secret: SecretStr = SecretStr("")
    # Pseudonym salt for redaction (§9). Kept apart from SESSION_SECRET so the worker never
    # holds the key that signs sessions (review R63).
    redaction_salt: SecretStr = SecretStr("")
    session_cookie_name: str = "__Host-ia_session"
    session_ttl_days: int = 30
    # `__Host-` cookies need Secure + Path=/ and no Domain; over plain http (local dev) some
    # browsers refuse them, so tests / local dev can fall back with COOKIE_INSECURE=1.
    cookie_secure: bool = True
    steam_api_key: SecretStr = SecretStr("")
    steam_openid_url: str = "https://steamcommunity.com/openid/login"
    steam_realm: str = "https://api.tammapol.com"
    public_api_url: str = "http://localhost:8000"
    frontend_origins: str = "http://localhost:3000"
    next_origins: str = ""            # extra allowed `next` origins (default: frontend_origins)
    http_timeout: float = 10.0
    # Requests per minute per client IP (backend.md §7); CF-Connecting-IP behind cloudflared.
    rate_limit_per_minute: int = 120
    rate_limit_uploads_per_minute: int = 12
    # Only these peers may set CF-Connecting-IP (the compose network of cloudflared).
    trusted_proxy_ips: str = ""

    # --- Upload limits (backend.md §4) -------------------------------------------------------
    max_upload_bytes: int = 512 * 1024 * 1024
    uploads_per_day: int = 10
    upload_expire_minutes: int = 60

    # --- Worker (backend.md §5) -------------------------------------------------------------
    worker_id: str = ""
    worker_poll_seconds: float = 5.0
    worker_heartbeat_seconds: float = 30.0

    # --- Misc -------------------------------------------------------------------------------
    admin_webhook_url: str = ""
    product_name: str = "ImpactAgent"
    # `development` enables the local-only simulated login (`POST /auth/dev-login`); every other
    # value keeps it disabled. Never set this in a public deployment.
    env: str = "production"
    # The profile the simulated login signs in (seeded by `scripts/seed_dev.py`).
    dev_steam_id: str = "76561190000000099"

    # --- Public sample match (landing, next-phase §A) ----------------------------------------
    # One match id that GET /sample publishes and that anonymous visitors may read, including
    # the 2D replay and a small anonymous coach budget. Empty = no public sample.
    sample_match_id: str = ""
    # Anonymous coach messages per client IP per day, only on the sample match (no DB row).
    sample_coach_messages_per_day: int = 3
    # A hard ceiling across every anonymous IP per day (cost protection on the free tier).
    sample_coach_messages_per_day_total: int = 60

    # --- AI coach (docs/design/coach.md §0, §6) --------------------------------------------
    gemini_api_key: SecretStr = SecretStr("")
    coach_provider: str = "gemini"          # gemini | fake (tests)
    # Verified from `client.models.list()` on 2026-11-21 (see `.collab/models-2026-11-21.md`);
    # never pick a model name from memory. gemini-3.5-flash-lite = newest non-preview Flash Lite.
    coach_model: str = "gemini-3.5-flash-lite"
    coach_name: str = "Agent"
    coach_messages_per_day: int = 30        # per user, rolling 24 h (coach_usage)
    coach_max_output_tokens: int = 1024     # answer budget only
    coach_thinking_budget: int = 0          # separate from the answer budget; 0 = model default
    coach_timeout_seconds: float = 45.0
    coach_max_tool_rounds: int = 4
    coach_max_history: int = 12

    # ---------------------------------------------------------------- helpers
    @property
    def frontend_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.frontend_origins.split(",") if o.strip()]

    @property
    def next_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.next_origins.split(",") if o.strip()] \
            or self.frontend_origin_list

    @property
    def r2_endpoint_url(self) -> str:
        if self.r2_endpoint:
            return self.r2_endpoint.rstrip("/")
        return f"https://{self.r2_account_id}.r2.cloudflarestorage.com"

    @property
    def r2_endpoint_host(self) -> str:
        return self.r2_endpoint_url.split("://", 1)[-1]

    @property
    def r2_use_ssl(self) -> bool:
        return self.r2_endpoint_url.startswith("https://")

    @property
    def r2_addressing_style(self) -> str:
        """boto3 spelling of `r2_url_style` (DuckDB says vhost, boto3 says virtual)."""
        return "virtual" if self.r2_url_style == "vhost" else "path"

    @property
    def cookie_name(self) -> str:
        return self.session_cookie_name if self.cookie_secure else "ia_session"

    def normalized_key_prefix(self) -> str:
        p = self.r2_key_prefix.strip()
        return f"{p}/" if p and not p.endswith("/") else p

    # ---------------------------------------------------------------- required secrets
    def require_session_secret(self) -> str:
        """JWT signing key. Refuses to run with an empty / short key (review R63)."""
        value = self.session_secret.get_secret_value()
        if len(value.encode("utf-8")) < MIN_SECRET_BYTES:
            raise RuntimeError(
                f"SESSION_SECRET must be at least {MIN_SECRET_BYTES} bytes; "
                "generate one with `openssl rand -hex 32` and put it in .env")
        return value

    def require_redaction_salt(self) -> str:
        value = self.redaction_salt.get_secret_value()
        if len(value.encode("utf-8")) < 8:
            raise RuntimeError("REDACTION_SALT must be set (at least 8 bytes) in .env")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
