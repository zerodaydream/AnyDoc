import json
import os
import re
from collections.abc import Collection
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, NoDecode, PydanticBaseSettingsSource, SettingsConfigDict

THINKING_ORDER = ["minimal", "low", "medium", "high", "xhigh"]


def clamp_level(level: str, supported: list[str]) -> str:
    """Nearest supported level (minimal -> low, xhigh -> high); ties go to the cheaper level."""
    if level in supported or not supported:
        return level
    i = THINKING_ORDER.index(level) if level in THINKING_ORDER else 2
    return min(supported, key=lambda s: (abs(THINKING_ORDER.index(s) - i), THINKING_ORDER.index(s)))


# Settings: config.json sections are flattened, "{APP_ENV}" follows the final APP_ENV.
_ROOT = Path(__file__).resolve().parents[2]
_CONFIG_JSON = _ROOT / "backend" / "config.json"
# One folder per environment: env/<name>/.env. A new environment is a new folder (scripts/provision_env.py).
ENV_DIR = _ROOT / "env"
ENV_NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")


def env_file() -> Path | None:
    """`env/<EVERYDOC_ENV>/.env` (dev when unset), or EVERYDOC_ENV_FILE ("" = none: containers, tests)."""
    if "EVERYDOC_ENV_FILE" in os.environ:
        return Path(os.environ["EVERYDOC_ENV_FILE"]) if os.environ["EVERYDOC_ENV_FILE"] else None
    name = os.environ.get("EVERYDOC_ENV", "dev")
    if not ENV_NAME.fullmatch(name) or not (ENV_DIR / name).is_dir():
        known = sorted(p.name for p in ENV_DIR.iterdir() if p.is_dir()) if ENV_DIR.is_dir() else []
        raise ValueError(f"EVERYDOC_ENV must name a folder under env/ {known}, not {name!r}")
    return ENV_DIR / name / ".env"


APP_ENV_PLACEHOLDER = "{APP_ENV}"


def flatten_config(raw: dict[str, Any], fields: Collection[str]) -> dict[str, Any]:
    """Config keys in env-var style (`APP_ENV`), optionally grouped in sections (`"LANGSMITH": {...}`). A section is
    a top-level object whose name isn't a setting; its keys are read as top-level keys. Unknown keys are ignored."""
    out: dict[str, Any] = {}
    for key, value in raw.items():
        name = key.lower()
        if name in fields:
            out[name] = value
        elif isinstance(value, dict):
            out.update({k.lower(): v for k, v in value.items() if k.lower() in fields})
    return out


class JsonConfigSource(PydanticBaseSettingsSource):
    """`backend/config.json` (EVERYDOC_CONFIG_FILE names another, e.g. the tests' copy). It must exist."""

    def __init__(self, settings_cls: type[BaseSettings]) -> None:
        super().__init__(settings_cls)
        path = Path(os.environ.get("EVERYDOC_CONFIG_FILE") or _CONFIG_JSON)
        raw = json.loads(path.read_text(encoding="utf-8"))
        self._data = flatten_config(raw, settings_cls.model_fields.keys())

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        return self._data.get(field_name), field_name, False

    def __call__(self) -> dict[str, Any]:
        return dict(self._data)


# Limit names the routes use (security/ratelimit.py); config.json's RATE_LIMITS must give each a "count/window".
RATE_LIMIT_NAMES = frozenset(
    {
        *("upload", "ask", "write", "share_create", "corrections", "avatar", "feedback", "dictation", "account"),
        *("sign_in", "recover", "username_check", "auth_session", "share_page", "share_file", "share_download"),
    }
)
_RATE = re.compile(r"^[1-9][0-9]{0,6}/[smhd]$")


class Settings(BaseSettings):
    """Every setting is required: non-secret values come from config.json, secrets from env/<env>/.env or the
    process environment (both override config.json). A missing key stops startup with its name."""

    model_config = SettingsConfigDict(env_file=env_file(), extra="ignore")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return init_settings, dotenv_settings, env_settings, JsonConfigSource(settings_cls), file_secret_settings

    app_env: str
    database_url: str
    cors_origins: Annotated[list[str], NoDecode]  # comma-separated in env

    local_owner_id: UUID
    local_workspace_id: UUID
    # Auth (D23). "local" = the single local user (dev, tests); "supabase" = Supabase Auth JWTs checked via JWKS.
    auth_provider: str
    supabase_url: str  # https://<project-ref>.supabase.co
    supabase_anon_key: str  # public client key (sent to the browser); never the service-role key
    supabase_secret_key: str  # server-only (.env): sends invite emails; empty = invites are list-only
    auth_audience: str
    auth_signup_open: bool  # False = only emails in the invites table may use the app
    auth_cookie_secure: bool  # the media cookie is Secure; False only for plain-http local testing
    app_url: str  # where password-reset emails send people back to
    support_email: str  # shown on the profile page ("write to us at …"); empty hides the line
    # File storage: "gdrive" (one Drive, local dev) or "r2" (Cloudflare R2, hosted; D24).
    storage_backend: str
    r2_account_id: str
    r2_bucket: str
    r2_jurisdiction: str  # "" (default), "eu", "fedramp" or "us"; jurisdictional buckets need the matching one
    r2_access_key_id: str  # .env: API token id
    r2_secret_access_key: str  # .env: SHA-256 of the API token value, shown once when the token is made
    # Google Drive file storage.
    google_client_id: str
    google_client_secret: str
    google_refresh_token: str
    gdrive_folder_name: str  # only used when the app folder is first created
    gdrive_auth_port: int  # consent redirect http://127.0.0.1:<port>, registered on the Web OAuth client
    # Plans (docs/SUBSCRIPTION.md). Off = everyone unlimited (local dev, tests). PLAN_LIMITS overrides the defaults
    # in billing/plans.py per plan; FREE_MODELS are the only models Free may use; LARGE_MODELS count against Pro's
    # large-model allowance.
    plans_enabled: bool
    trial_days: int  # Pro trial on first sign-in, no card; 0 = none
    pro_price_usd: int  # per year, shown on the plans page
    plan_limits: dict[str, dict[str, Any]]
    free_models: list[str]
    large_models: list[str]
    admin_token: str  # enables /api/admin/* (sent as X-Admin-Token); empty = admin endpoints don't exist

    max_upload_mb: int
    max_pages: int
    max_text_chars: int  # TXT/MD: roughly 500 pages of prose
    parse_timeout_s: int
    parse_memory_mb: int
    query_timeout_s: int  # one table query plan (CSV), run in the parsing sandbox
    # PPTX slides are rendered by LibreOffice headless (ADR-0012). Empty path = find `soffice` on PATH. Keep the
    # timeout well under PARSE_TIMEOUT_S: reading the deck and matching text run after it in the same sandbox.
    soffice_path: str
    pptx_render_timeout_s: int
    # Formats that may run OCR (images, scanned PDF pages, ADR-0013) get a longer sandbox budget: ~5 s per page on CPU.
    ocr_timeout_s: int
    # OCR models peak ~1.2 GB resident on a 12 MP photo, ~1 GB on a 20-page scan (Linux, 2026-12-02); not per page.
    ocr_memory_mb: int
    # Audio (ADR-0014): local speech recognition + speaker diarization, ~0.4 x real time on 2 CPU threads. The
    # recogniser needs ~1 GB beside the decoded recording (~230 MB an hour), so audio gets its own sandbox budget.
    # A 60-minute video: speech ~15 min, frames + OCR ~5 min, a transcode (non-H.264 originals) ~12 min (D21).
    asr_timeout_s: int
    asr_memory_mb: int
    asr_threads: int
    asr_language: str  # English only for now; stored on each transcript so more languages add a model
    asr_model_dir: str  # empty = ~/.cache/everydoc/models; models are fetched there on first use (~520 MB)
    # Live dictation in the composer (transcription/live.py, api/dictation.py): Parakeet in the API process.
    dictation_enabled: bool
    dictation_max_s: int = Field(ge=5, le=600)  # one dictation's audio
    dictation_concurrency: int = Field(ge=1)  # decodes at once per process (each uses ASR_THREADS)
    dictation_max_sessions: int = Field(ge=1)  # open dictations per process; more are told to retry
    max_audio_minutes: int
    # Video (ADR-0016): its own upload cap (documents keep MAX_UPLOAD_MB) and length limit.
    max_video_mb: int
    max_video_minutes: int
    diarization_enabled: bool
    diarization_threshold: float  # voice distance below which two stretches are the same speaker
    ffmpeg_path: str  # empty = find on PATH
    ffprobe_path: str
    worker_concurrency: int
    enabled_features: dict[str, bool]

    llm_provider: str  # default picker tab: gemini | groq; "fake" forces the offline model
    gemini_api_key: str
    groq_api_key: str
    llm_answer_model: str
    llm_fast_model: str
    llm_timeout_s: float
    # Models users may pick, with their thinking levels: {"model": "low,medium,high*"} ("*" marks that model's
    # default; "off*" makes no thinking the default). The answer model is the default and is always allowed.
    models_enabled: dict[str, str]
    llm_thinking_levels: Annotated[list[str], NoDecode]
    llm_thinking_default: str  # for a model not in MODELS_ENABLED (or listed without a "*")
    # Groq models (direct answers, no thinking), offered on the picker's Groq tab when GROQ_API_KEY is set.
    groq_answer_model: str
    groq_fast_model: str
    groq_models_enabled: dict[str, str]
    # Document tokens per Groq answer. The free plan caps input at 7,000 tokens a minute (measured 2026-11-27); this
    # leaves room for instructions, schema, question and history.
    groq_context_token_budget: int
    max_question_chars: int
    # Vision model (ADR-0013): describes pictures and reads handwriting/signatures the OCR couldn't. Sends page images
    # and crops to the provider; off when false. Results are labelled as AI readings, never as document text.
    vision_enabled: bool
    vision_model: str
    vision_max_calls: int  # per document version; the rest are skipped and counted in metadata
    vision_concurrency: int
    # Upload screening: every picture a file holds (sampled) is scored by a local NSFW classifier before anything is
    # sent to a model or indexed; a score at or above the threshold refuses the file (backend/moderation).
    moderation_enabled: bool
    moderation_threshold: float = Field(gt=0, le=1)
    moderation_max_pictures: int
    # Malware scan (backend/moderation/malware.py): every upload is streamed to clamd before it is read. Empty
    # CLAMD_ADDRESS = off. CLAMD_STREAM_MAX_MB must equal clamd's StreamMaxLength and cover the largest upload.
    clamd_address: str  # host:port, e.g. clamav:3310
    clamd_timeout_s: int = Field(ge=5)
    clamd_stream_max_mb: int = Field(ge=1, le=2000)  # clamd can't scan files over 2 GB
    # Documents up to this many tokens are sent whole; bigger ones send the best passages that fill it.
    full_context_token_budget: int
    quote_fuzzy_min: float = Field(ge=50, le=100)
    history_turns: int
    share_ttl_days: int = Field(ge=1, le=365)  # a public share link works this long (api/shares.py)
    share_document_ttl_days: int = Field(ge=1, le=365)  # ...and one that includes the whole document
    # App rate limits (security/ratelimit.py): name -> "count/window" (window s, m, h or d), counted in Postgres per
    # signed-in user or per visitor, shared by every process. Burst protection on every plan; quotas live in billing/.
    rate_limits: dict[str, str]
    # The header our own proxy overwrites with the visitor's IP (nginx: x-real-ip; Cloudflare Tunnel: cf-connecting-ip).
    # Empty uses the socket peer. Trusted as is: set it only when the API is reachable through that proxy alone.
    client_ip_header: str
    # Retention (backend/lifecycle/retention.py): Free documents unopened for RETENTION_IDLE_DAYS are deleted, with
    # an email RETENTION_WARN_DAYS before; a paid plan keeps them until RETENTION_GRACE_DAYS after it ends. Off until
    # launch.
    retention_enabled: bool
    retention_idle_days: int = Field(ge=7)
    retention_warn_days: int = Field(ge=1)
    retention_grace_days: int = Field(ge=0)
    # A deleted account is locked at once and purged after this many days; signing in before then can restore it.
    account_deletion_grace_days: int = Field(ge=0, le=30)
    # Backups (backend/backup): a daily pg_dump, uploaded to its own R2 bucket in the R2_ACCOUNT_ID account. Dumps
    # older than BACKUP_KEEP_DAYS are deleted after a good upload, but the newest BACKUP_KEEP_MIN always stay.
    # Empty BACKUP_R2_* keys fall back to R2_*. BACKUP_DIR (a local folder instead of R2) is for dev and tests only.
    backup_enabled: bool
    backup_r2_bucket: str
    backup_r2_access_key_id: str
    backup_r2_secret_access_key: str
    backup_dir: str
    backup_keep_days: int = Field(ge=1)
    backup_keep_min: int = Field(ge=1)
    backup_timeout_s: int = Field(ge=60)
    pg_dump_path: str  # empty = find on PATH; must be the server's major version or newer
    pg_restore_path: str
    # Email (backend/notify): "auto" sends through Resend when RESEND_API_KEY (.env) is set, else skips (and logs that
    # it skipped, never the message). The sender's domain must be verified in Resend.
    email_provider: str = Field(pattern="^(auto|resend|off)$")
    resend_api_key: str
    email_from: str
    intent_timeout_s: float  # routing a message (answering/intent.py); on timeout it is a document question
    # Web lookup when the document can't answer: the answer model asks for it with `web_query`, a search engine runs
    # it (backend/websearch/), and a second call answers only from the hits, quoting them. Sends the search query
    # (never document text) to the engine; off unless config.json or env turns it on.
    web_search_enabled: bool
    web_search_provider: str  # auto (Tavily with a key, else ddgs) | tavily | ddgs
    tavily_api_key: str
    web_search_max_results: int
    web_search_timeout_s: float

    embed_provider: str
    embed_model: str
    embed_dim: int
    embed_device: str
    embed_batch_size: int

    langsmith_tracing: bool
    langsmith_api_key: str
    langsmith_endpoint: str
    langsmith_agent_id: str
    langsmith_agent_environment: str
    langsmith_project: str
    trace_content: bool

    # OpenTelemetry traces (observability/otel.py). Off unless enabled AND an endpoint is set.
    otel_enabled: bool
    otel_service_name: str  # each process appends its role: everydoc-api, everydoc-worker
    otel_exporter_otlp_endpoint: str  # OTLP/HTTP base URL, e.g. http://localhost:4318 (/v1/traces is added)
    otel_exporter_otlp_headers: str  # secret: "key=value,key2=value2" (backend auth header), from .env only
    otel_traces_sampler_ratio: float = Field(ge=0.0, le=1.0)  # share of new traces kept
    # Sentry error reports (D35, observability/errors.py): off without a DSN. Scrubbed to types, frames and ids.
    sentry_dsn: str  # from .env only
    sentry_release: str  # e.g. the git sha the image was built from
    sentry_sample_rate: float = Field(ge=0.0, le=1.0)  # share of error events sent

    @model_validator(mode="after")
    def _fill_app_env(self) -> "Settings":
        """`{APP_ENV}` in any text setting becomes the final APP_ENV"""
        for name, value in self.__dict__.items():
            if isinstance(value, str) and APP_ENV_PLACEHOLDER in value and name != "app_env":
                object.__setattr__(self, name, value.replace(APP_ENV_PLACEHOLDER, self.app_env))
        return self

    @field_validator("cors_origins", "llm_thinking_levels", mode="before")
    @classmethod
    def _split_list(cls, v: object) -> object:
        return [o.strip() for o in v.split(",") if o.strip()] if isinstance(v, str) else v

    @model_validator(mode="after")
    def _scan_covers_uploads(self) -> "Settings":
        """With scanning on, the largest upload must fit in one clamd stream, or it could never pass."""
        largest = max(self.max_upload_mb, self.max_video_mb)
        if self.clamd_address and self.clamd_stream_max_mb < largest:
            raise ValueError(f"CLAMD_STREAM_MAX_MB {self.clamd_stream_max_mb} is below the largest upload, {largest}")
        return self

    @field_validator("rate_limits")
    @classmethod
    def _rate_specs(cls, v: dict[str, str]) -> dict[str, str]:
        missing = RATE_LIMIT_NAMES - set(v)
        bad = [k for k, spec in v.items() if not _RATE.match(spec)]
        if missing or bad:
            raise ValueError(f"RATE_LIMITS needs every name with a 'count/s|m|h|d' value; missing {missing}, bad {bad}")
        return v

    @property
    def providers(self) -> list[str]:
        """LLM providers in the model picker: those with a key. With no key (or LLM_PROVIDER=fake) the offline fake
        model answers for the Gemini list."""
        keys = {"gemini": self.gemini_api_key, "groq": self.groq_api_key}
        on = [p for p, key in keys.items() if key] if self.llm_provider != "fake" else []
        return on or ["gemini"]

    def provider_for(self, model: str) -> str:
        groq = {self.groq_answer_model, self.groq_fast_model, *self.groq_models_enabled}
        return "groq" if model in groq else "gemini"

    def fast_model_for(self, model: str) -> str:
        """The cheap model of the provider serving `model`: small structured tasks (table query plans) run on it."""
        return self.groq_fast_model if self.provider_for(model) == "groq" else self.llm_fast_model

    def models_for(self, provider: str) -> list[str]:
        """The provider's models, its answer model first. Groq's live in separate keys because dict settings from
        .env merge into config.json's instead of replacing them."""
        if provider == "groq":
            return list(dict.fromkeys([self.groq_answer_model, *self.groq_models_enabled]))
        return list(dict.fromkeys([self.llm_answer_model, *self.models_enabled]))

    @property
    def default_model(self) -> str:
        """LLM_PROVIDER picks the default tab; its answer model is the default model."""
        return self.models_for(self.llm_provider if self.llm_provider in self.providers else self.providers[0])[0]

    def context_budget(self, model: str) -> int:
        """Document tokens one answer may send to this model's provider."""
        return self.groq_context_token_budget if self.provider_for(model) == "groq" else self.full_context_token_budget

    @property
    def allowed_models(self) -> list[str]:
        return [m for p in self.providers for m in self.models_for(p)]

    @property
    def thinking_levels(self) -> list[str]:
        return [lvl.lower() for lvl in self.llm_thinking_levels]

    def thinking_for(self, model: str) -> tuple[list[str], str]:
        """(levels this model accepts, its default), in canonical order and within LLM_THINKING_LEVELS."""
        spec = (
            self.groq_models_enabled.get(model, "")
            if self.provider_for(model) == "groq"
            else self.models_enabled.get(model)
        )
        if spec is None:
            levels, default = self.thinking_levels, self.llm_thinking_default.lower()
        else:
            items = [x.strip().lower() for x in spec.split(",") if x.strip()]
            levels = [x.rstrip("*") for x in items]
            default = next((x.rstrip("*") for x in items if x.endswith("*")), self.llm_thinking_default.lower())
        levels = [lv for lv in THINKING_ORDER if lv in levels and lv in self.thinking_levels]
        return levels, (default if default in levels or default == "off" else clamp_level(default, levels))

    @property
    def psycopg_dsn(self) -> str:
        """Plain libpq DSN for procrastinate/psycopg (no SQLAlchemy driver suffix)."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    """The process's settings. A missing or invalid key stops it, naming keys only: pydantic's own message would
    echo the input values, secrets included."""
    try:
        s = Settings()
    except ValidationError as e:
        bad = [f"{'.'.join(map(str, x['loc'])).upper()}: {x['msg']}" for x in e.errors(include_input=False)]
        where = env_file() or "the process environment"
        raise SystemExit(
            f"Settings incomplete or invalid (backend/config.json, {where}):\n  " + "\n  ".join(bad)
        ) from None
    from backend.observability.tracing import configure_tracing_env

    configure_tracing_env(s)
    return s
