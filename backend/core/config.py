import json
import os
import re
from collections.abc import Collection
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from pydantic import Field, field_validator, model_validator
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
_CONFIG_JSON = Path(__file__).resolve().parents[1] / "config.json"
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
    """`backend/config.json`. EVERYDOC_CONFIG_FILE="" disables it (tests)."""

    def __init__(self, settings_cls: type[BaseSettings]) -> None:
        super().__init__(settings_cls)
        path = os.environ.get("EVERYDOC_CONFIG_FILE", str(_CONFIG_JSON))
        raw = json.loads(Path(path).read_text(encoding="utf-8")) if path and Path(path).is_file() else {}
        self._data = flatten_config(raw, settings_cls.model_fields.keys())

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        return self._data.get(field_name), field_name, False

    def __call__(self) -> dict[str, Any]:
        return dict(self._data)


# Defaults for RATE_LIMITS; config.json's RATE_LIMITS replaces the whole table.
RATE_LIMITS = {
    # per signed-in user
    "upload": "10/m",
    "ask": "20/m",
    "write": "60/m",  # creating, renaming, deleting, cancelling, retrying, rating
    "share_create": "20/m",
    "corrections": "60/m",
    "avatar": "10/m",
    "feedback": "20/d",
    "dictation": "10/m",
    "account": "5/h",
    # per visitor (IP)
    "sign_in": "5/m",
    "recover": "3/m",
    "username_check": "30/m",
    "auth_session": "20/m",
    "share_page": "60/m",
    "share_file": "600/m",  # video playback and pdf.js read in many Range requests
    "share_download": "20/h",
}
_RATE = re.compile(r"^[1-9][0-9]{0,6}/[smhd]$")


class Settings(BaseSettings):
    # EVERYDOC_ENV_FILE="" disables the file (tests). Production has no .env, so real env vars apply.
    model_config = SettingsConfigDict(env_file=os.environ.get("EVERYDOC_ENV_FILE", ".env") or None, extra="ignore")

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

    app_env: str = "local"
    database_url: str = "postgresql+psycopg://everydoc:everydoc@localhost:5432/everydoc"
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173"]  # comma-separated in env

    local_owner_id: UUID = UUID("9105e1ea-cf1a-485a-b827-4878842be619")
    local_workspace_id: UUID = UUID("62671d53-cf13-438b-84f9-02f008942491")
    # Auth (D23). "local" = the single local user (dev, tests); "supabase" = Supabase Auth JWTs checked via JWKS.
    auth_provider: str = "local"
    supabase_url: str = ""  # https://<project-ref>.supabase.co
    supabase_anon_key: str = ""  # public client key (sent to the browser); never the service-role key
    supabase_secret_key: str = ""  # server-only (.env): sends invite emails; empty = invites are list-only
    auth_audience: str = "authenticated"
    auth_signup_open: bool = False  # False = only emails in the invites table may use the app
    auth_cookie_secure: bool = True  # the media cookie is Secure; False only for plain-http local testing
    app_url: str = "http://localhost:5173"  # where password-reset emails send people back to
    support_email: str = ""  # shown on the profile page ("write to us at …"); empty hides the line
    # File storage: "gdrive" (one Drive, local dev) or "r2" (Cloudflare R2, hosted; D24).
    storage_backend: str = "gdrive"
    r2_account_id: str = ""
    r2_bucket: str = ""
    r2_jurisdiction: str = ""  # "" (default), "eu", "fedramp" or "us"; jurisdictional buckets need the matching one
    r2_access_key_id: str = ""  # .env: API token id
    r2_secret_access_key: str = ""  # .env: SHA-256 of the API token value, shown once when the token is made
    # Google Drive file storage.
    google_client_id: str = ""
    google_client_secret: str = ""
    google_refresh_token: str = ""
    gdrive_folder_name: str = "EveryDoc_Ingestion_V1"  # only used when the app folder is first created
    gdrive_auth_port: int = 8765  # consent redirect http://127.0.0.1:<port>, registered on the Web OAuth client
    # Plans (docs/SUBSCRIPTION.md). Off = everyone unlimited (local dev, tests). PLAN_LIMITS overrides the defaults
    # in billing/plans.py per plan; FREE_MODELS are the only models Free may use; LARGE_MODELS count against Pro's
    # large-model allowance.
    plans_enabled: bool = False
    trial_days: int = 14  # Pro trial on first sign-in, no card; 0 = none
    pro_price_usd: int = 70  # per year, shown on the plans page
    plan_limits: dict[str, dict[str, Any]] = {}
    free_models: list[str] = []
    large_models: list[str] = []
    admin_token: str = ""  # enables /api/admin/* (sent as X-Admin-Token); empty = admin endpoints don't exist

    max_upload_mb: int = 100
    max_pages: int = 500
    max_text_chars: int = 2_000_000  # TXT/MD: roughly 500 pages of prose
    parse_timeout_s: int = 120
    parse_memory_mb: int = 1024
    query_timeout_s: int = 30  # one table query plan (CSV), run in the parsing sandbox
    # PPTX slides are rendered by LibreOffice headless (ADR-0012). Empty path = find `soffice` on PATH. Keep the
    # timeout well under PARSE_TIMEOUT_S: reading the deck and matching text run after it in the same sandbox.
    soffice_path: str = ""
    pptx_render_timeout_s: int = 60
    # Formats that may run OCR (images, scanned PDF pages, ADR-0013) get a longer sandbox budget: ~5 s per page on CPU.
    ocr_timeout_s: int = 1800
    # OCR models peak ~1.2 GB resident on a 12 MP photo, ~1 GB on a 20-page scan (Linux, 2026-12-02); not per page.
    ocr_memory_mb: int = 2048
    # Audio (ADR-0014): local speech recognition + speaker diarization, ~0.4 x real time on 2 CPU threads. The
    # recogniser needs ~1 GB beside the decoded recording (~230 MB an hour), so audio gets its own sandbox budget.
    # A 60-minute video: speech ~15 min, frames + OCR ~5 min, a transcode (non-H.264 originals) ~12 min (D21).
    asr_timeout_s: int = 7200
    asr_memory_mb: int = 3072
    asr_threads: int = 2
    asr_language: str = "en"  # English only for now; stored on each transcript so more languages add a model
    asr_model_dir: str = ""  # empty = ~/.cache/everydoc/models; models are fetched there on first use (~520 MB)
    # Live dictation in the composer (transcription/live.py, api/dictation.py): Parakeet in the API process.
    dictation_enabled: bool = True
    dictation_max_s: int = Field(120, ge=5, le=600)  # one dictation's audio
    dictation_concurrency: int = Field(2, ge=1)  # decodes at once per process (each uses ASR_THREADS)
    dictation_max_sessions: int = Field(8, ge=1)  # open dictations per process; more are told to retry
    max_audio_minutes: int = 60
    # Video (ADR-0016): its own upload cap (documents keep MAX_UPLOAD_MB) and length limit.
    max_video_mb: int = 500
    max_video_minutes: int = 60
    diarization_enabled: bool = True
    diarization_threshold: float = 0.6  # voice distance below which two stretches are the same speaker
    ffmpeg_path: str = ""  # empty = find on PATH
    ffprobe_path: str = ""
    worker_concurrency: int = 2
    enabled_features: dict[str, bool] = {}

    llm_provider: str = "gemini"  # default picker tab: gemini | groq; "fake" forces the offline model
    gemini_api_key: str = ""
    groq_api_key: str = ""
    llm_answer_model: str = "gemini-3.8-flash"
    llm_fast_model: str = "gemini-3.5-flash-lite"
    llm_timeout_s: float = 120.0
    # Models users may pick, with their thinking levels: {"model": "low,medium,high*"} ("*" marks that model's
    # default; "off*" makes no thinking the default). The answer model is the default and is always allowed.
    models_enabled: dict[str, str] = {}
    llm_thinking_levels: Annotated[list[str], NoDecode] = ["minimal", "low", "medium", "high", "xhigh"]
    llm_thinking_default: str = "medium"  # for a model not in MODELS_ENABLED (or listed without a "*")
    # Groq models (direct answers, no thinking), offered on the picker's Groq tab when GROQ_API_KEY is set.
    groq_answer_model: str = "qwen/qwen3.8-27b"
    groq_fast_model: str = "qwen/qwen3.8-27b"
    groq_models_enabled: dict[str, str] = {}
    # Document tokens per Groq answer. The free plan caps input at 7,000 tokens a minute (measured 2026-11-27); this
    # leaves room for instructions, schema, question and history.
    groq_context_token_budget: int = 4000
    max_question_chars: int = 4000
    # Vision model (ADR-0013): describes pictures and reads handwriting/signatures the OCR couldn't. Sends page images
    # and crops to the provider; off when false. Results are labelled as AI readings, never as document text.
    vision_enabled: bool = True
    vision_model: str = "gemini-3.5-flash-lite"
    vision_max_calls: int = 40  # per document version; the rest are skipped and counted in metadata
    vision_concurrency: int = 2
    # Upload screening: every picture a file holds (sampled) is scored by a local NSFW classifier before anything is
    # sent to a model or indexed; a score at or above the threshold refuses the file (backend/moderation).
    moderation_enabled: bool = True
    moderation_threshold: float = Field(0.85, gt=0, le=1)
    moderation_max_pictures: int = 32
    # Malware scan (backend/moderation/malware.py): every upload is streamed to clamd before it is read. Empty
    # CLAMD_ADDRESS = off. CLAMD_STREAM_MAX_MB must equal clamd's StreamMaxLength and cover the largest upload.
    clamd_address: str = ""  # host:port, e.g. clamav:3310
    clamd_timeout_s: int = Field(300, ge=5)
    clamd_stream_max_mb: int = Field(520, ge=1, le=2000)  # clamd can't scan files over 2 GB
    # Documents up to this many tokens are sent whole; bigger ones send the best passages that fill it.
    full_context_token_budget: int = 30_000
    quote_fuzzy_min: float = Field(90.0, ge=50, le=100)
    history_turns: int = 6
    share_ttl_days: int = Field(30, ge=1, le=365)  # a public share link works this long (api/shares.py)
    share_document_ttl_days: int = Field(7, ge=1, le=365)  # ...and one that includes the whole document
    # App rate limits (security/ratelimit.py): name -> "count/window" (window s, m, h or d), counted in Postgres per
    # signed-in user or per visitor, shared by every process. Burst protection on every plan; quotas live in billing/.
    rate_limits: dict[str, str] = Field(default_factory=lambda: dict(RATE_LIMITS))
    # The header our own proxy overwrites with the visitor's IP (nginx: x-real-ip; Cloudflare Tunnel: cf-connecting-ip).
    # Empty uses the socket peer. Trusted as is: set it only when the API is reachable through that proxy alone.
    client_ip_header: str = ""
    # Retention (backend/lifecycle/retention.py): Free documents unopened for RETENTION_IDLE_DAYS are deleted, with
    # an email RETENTION_WARN_DAYS before; a paid plan keeps them until RETENTION_GRACE_DAYS after it ends. Off until
    # launch.
    retention_enabled: bool = False
    retention_idle_days: int = Field(90, ge=7)
    retention_warn_days: int = Field(14, ge=1)
    retention_grace_days: int = Field(30, ge=0)
    # A deleted account is locked at once and purged after this many days; signing in before then can restore it.
    account_deletion_grace_days: int = Field(7, ge=0, le=30)
    # Email (backend/notify): "auto" sends through Resend when RESEND_API_KEY (.env) is set, else skips (and logs that
    # it skipped, never the message). The sender's domain must be verified in Resend.
    email_provider: str = Field("auto", pattern="^(auto|resend|off)$")
    resend_api_key: str = ""
    email_from: str = "EveryDoc <noreply@everydocai.com>"
    intent_timeout_s: float = 5.0  # routing a message (answering/intent.py); on timeout it is a document question
    # Web lookup when the document can't answer: the answer model asks for it with `web_query`, a search engine runs
    # it (backend/websearch/), and a second call answers only from the hits, quoting them. Sends the search query
    # (never document text) to the engine; off unless config.json or env turns it on.
    web_search_enabled: bool = False
    web_search_provider: str = "auto"  # auto (Tavily with a key, else ddgs) | tavily | ddgs
    tavily_api_key: str = ""
    web_search_max_results: int = 5
    web_search_timeout_s: float = 15.0

    embed_provider: str = "local"
    embed_model: str = "microsoft/harrier-oss-v1-270m"
    embed_dim: int = 640
    embed_device: str = "auto"
    embed_batch_size: int = 16

    langsmith_tracing: bool = False
    langsmith_api_key: str = ""
    langsmith_endpoint: str = ""
    langsmith_agent_id: str = ""
    langsmith_agent_environment: str = "local"
    langsmith_project: str = "everydoc-local"
    trace_content: bool = False

    # OpenTelemetry traces (observability/otel.py). Off unless enabled AND an endpoint is set.
    otel_enabled: bool = False
    otel_service_name: str = "everydoc"  # each process appends its role: everydoc-api, everydoc-worker
    otel_exporter_otlp_endpoint: str = ""  # OTLP/HTTP base URL, e.g. http://localhost:4318 (/v1/traces is added)
    otel_exporter_otlp_headers: str = ""  # secret: "key=value,key2=value2" (backend auth header), from .env only
    otel_traces_sampler_ratio: float = Field(default=1.0, ge=0.0, le=1.0)  # share of new traces kept
    # Sentry error reports (D35, observability/errors.py): off without a DSN. Scrubbed to types, frames and ids.
    sentry_dsn: str = ""  # from .env only
    sentry_release: str = ""  # e.g. the git sha the image was built from
    sentry_sample_rate: float = Field(default=1.0, ge=0.0, le=1.0)  # share of error events sent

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
        missing = set(RATE_LIMITS) - set(v)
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
    s = Settings()
    from backend.observability.tracing import configure_tracing_env

    configure_tracing_env(s)
    return s
