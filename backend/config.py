"""Validated configuration loader for TinyLM FastAPI backend (Phase 18)."""

from __future__ import annotations

from dataclasses import dataclass, field
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import sys
from typing import Any

from backend.neon_client import validate_neon_api_base_url


_RENDER_PRIVATE_CIDRS: tuple[str, ...] = (
    "127.0.0.1/32",
    "::1/128",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "100.64.0.0/10",
)


def _parse_trusted_proxies(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(part).strip() for part in raw if str(part).strip()]
    else:
        raise ValueError(f"'trusted_proxy_ips' must be a list or comma-separated string, got {type(raw).__name__}.")

    cidrs: list[str] = []
    for item in items:
        lowered = item.lower()
        if lowered in {"render", "private"}:
            cidrs.extend(_RENDER_PRIVATE_CIDRS)
            continue
        if lowered == "*":
            raise ValueError("Wildcard '*' in TRUSTED_PROXY_IPS is prohibited.")
        try:
            net = ipaddress.ip_network(item, strict=False)
        except ValueError as exc:
            raise ValueError(f"Invalid CIDR/IP in TRUSTED_PROXY_IPS: {item!r}.") from exc
        cidrs.append(str(net))
    return tuple(dict.fromkeys(cidrs))


DEFAULT_BACKEND_CONFIG_PATH = Path("configs/backend.json")
DEFAULT_DOTENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def _is_running_under_unit_test_runner() -> bool:
    main_mod = sys.modules.get("__main__")
    main_pkg = getattr(main_mod, "__package__", None)
    main_file = str(getattr(main_mod, "__file__", "") or "").lower()
    if main_pkg == "unittest" or Path(main_file).name.startswith("test_") or "unittest" in Path(main_file).parts:
        return True
    return "pytest" in sys.modules


def load_project_dotenv(dotenv_path: Path | None = None) -> dict[str, str]:
    """Load key=value pairs from root `.env` without overriding explicit process env vars."""
    if dotenv_path is None:
        if os.environ.get("TINYLM_DISABLE_DOTENV", "").strip().lower() in {"1", "true", "yes"}:
            return {}
        if _is_running_under_unit_test_runner() and os.environ.get("TINYLM_LOAD_DOTENV", "").strip().lower() not in {
            "1",
            "true",
            "yes",
        }:
            return {}
    target = dotenv_path or DEFAULT_DOTENV_PATH
    if not target.is_file():
        return {}

    loaded: dict[str, str] = {}
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key_raw, val_raw = line.split("=", 1)
        key = key_raw.strip()
        if not key:
            continue
        val = val_raw.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            val = val[1:-1]
        loaded[key] = val
        if key not in os.environ:
            os.environ[key] = val
    return loaded

DEFAULT_ALLOWED_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
)


def _require_non_bool_int(name: str, value: Any, minimum: int = 1, maximum: int | None = None) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"Setting '{name}' must be an integer, got {value!r}.")
    if value < minimum:
        raise ValueError(f"Setting '{name}' must be >= {minimum}, got {value}.")
    if maximum is not None and value > maximum:
        raise ValueError(f"Setting '{name}' must be <= {maximum}, got {value}.")
    return int(value)


def _parse_bool(name: str, value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    raise ValueError(f"Setting '{name}' must be a boolean, got {value!r}.")


def _parse_int_env(name: str, raw: str) -> int:
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Environment variable '{name}' must be an integer, got {raw!r}.") from exc


def _parse_float_env(name: str, raw: str) -> float:
    try:
        val = float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Environment variable '{name}' must be a float, got {raw!r}.") from exc
    if not math.isfinite(val):
        raise ValueError(f"Environment variable '{name}' must be finite, got {raw!r}.")
    return val


def _parse_origins(raw: Any) -> tuple[str, ...]:
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped.startswith("["):
            parsed = json.loads(stripped)
            if not isinstance(parsed, list):
                raise ValueError("TINYLM_ALLOWED_ORIGINS JSON must be a list of origin strings.")
            items = parsed
        else:
            items = [part.strip() for part in stripped.split(",") if part.strip()]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        raise ValueError(f"'allowed_origins' must be a list or comma-separated string, got {type(raw).__name__}.")

    origins: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"Invalid CORS origin entry: {item!r}.")
        cleaned = item.strip().rstrip("/")
        if cleaned == "*":
            raise ValueError("Wildcard '*' CORS origin is prohibited; configure explicit origins.")
        if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
            raise ValueError(f"CORS origin must start with http:// or https://, got {cleaned!r}.")
        origins.append(cleaned)

    if not origins:
        raise ValueError("'allowed_origins' must contain at least one explicit origin.")
    return tuple(origins)


@dataclass(frozen=True)
class DefaultGenerationSettings:
    """Default generation settings advertised by backend and applied when omitted."""

    max_new_tokens: int = 120
    temperature: float = 0.8
    top_k: int | None = 40
    top_p: float | None = 0.9
    greedy: bool = False
    seed: int | None = 42

    def validate(self, max_allowed_tokens: int = 512) -> None:
        _require_non_bool_int("default_generation.max_new_tokens", self.max_new_tokens, minimum=1, maximum=max_allowed_tokens)
        if (
            not isinstance(self.temperature, (int, float))
            or isinstance(self.temperature, bool)
            or not math.isfinite(float(self.temperature))
            or not (0.0 < float(self.temperature) <= 2.0)
        ):
            raise ValueError(f"Invalid default temperature: {self.temperature!r}.")
        if self.top_k is not None:
            _require_non_bool_int("default_generation.top_k", self.top_k, minimum=1, maximum=512)
        if self.top_p is not None and (
            not isinstance(self.top_p, (int, float))
            or isinstance(self.top_p, bool)
            or not math.isfinite(float(self.top_p))
            or not (0.0 < float(self.top_p) <= 1.0)
        ):
            raise ValueError(f"Invalid default top_p: {self.top_p!r}.")
        if not isinstance(self.greedy, bool):
            raise ValueError(f"Invalid default greedy flag: {self.greedy!r}.")
        if self.seed is not None:
            _require_non_bool_int("default_generation.seed", self.seed, minimum=0, maximum=2_147_483_647)


@dataclass(frozen=True)
class BackendSettings:
    """Non-secret runtime settings for TinyLM FastAPI backend."""

    host: str = "127.0.0.1"
    port: int = 8000
    checkpoint_path: str = "checkpoints/bpe_512/best.pt"
    vocab_path: str = "tokenizer/bpe_vocab.json"
    merges_path: str | None = None
    tokenizer_type: str = "auto"
    device: str = "cpu"
    max_allowed_tokens: int = 512
    max_prompt_chars: int = 4000
    max_request_bytes: int = 16384
    max_concurrent_requests: int = 4
    allowed_origins: tuple[str, ...] = DEFAULT_ALLOWED_ORIGINS
    default_generation: DefaultGenerationSettings = field(default_factory=DefaultGenerationSettings)
    fail_fast_on_startup: bool = False
    database_url: str | None = None
    jwt_secret: str | None = None
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7
    invitation_token_expire_hours: int = 72
    frontend_base_url: str = "http://localhost:5173"
    cookie_secure: bool = False
    expose_dev_invite_url: bool = False
    login_max_attempts: int = 5
    login_window_seconds: int = 300
    document_storage_provider: str = "local"
    local_document_storage_dir: str = "data/document_store"
    max_upload_file_bytes: int = 15 * 1024 * 1024
    r2_endpoint_url: str | None = None
    r2_bucket_name: str | None = None
    r2_access_key_id: str | None = None
    r2_secret_access_key: str | None = None
    embedding_provider: str = "deterministic"
    embedding_dimension: int = 768
    gemini_api_key: str | None = None
    gemini_embedding_model: str = "gemini-embedding-001"
    chunk_size: int = 500
    chunk_overlap: int = 100
    llm_provider: str = "gemini"
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_timeout_seconds: float = 20.0
    max_output_tokens: int = 768
    rag_top_k: int = 5
    rag_min_similarity: float = 0.15
    rag_semantic_min_similarity: float = 0.58
    rag_max_context_chars: int = 4000
    chat_max_question_chars: int = 2000
    chat_rate_limit_max_requests: int = 20
    chat_rate_limit_window_seconds: int = 60
    enable_legacy_generate: bool | None = None
    trusted_proxy_ips: tuple[str, ...] = ()
    memory_enabled: bool = False
    memory_classifier_use_llm: bool = False
    memory_context_allow_external_llm: bool = False
    memory_api_daily_calls_per_employee_limit: int = 20
    memory_api_daily_calls_global_limit: int = 100
    memory_collection_name: str = "employee_memories"
    memory_top_k: int = 5
    memory_min_score: float = 0.35
    memory_dir: str | None = None
    memory_model: str | None = None
    temporary_memory_default_days: int = 30
    temporary_memory_top_k: int = 5
    temporary_memory_cleanup_on_read: bool = True
    neon_api_key: str | None = None
    neon_api_base_url: str = "https://console.neon.tech/api/v2"
    neon_org_id: str | None = None
    neon_region_id: str | None = None
    neon_pg_version: int = 17
    neon_timeout_seconds: float = 20.0
    neon_readiness_timeout_seconds: float = 30.0
    neon_readiness_poll_interval_seconds: float = 0.5
    tenant_secret_encryption_key: str | None = None
    tenant_pool_max_cached_clients: int = 16
    tenant_db_pool_size: int = 1
    tenant_db_max_overflow: int = 1
    tenant_auto_provision_on_activation: bool = True
    tenant_provisioning_dispatcher_enabled: bool = False
    tenant_provisioning_dispatch_interval_seconds: float = 15.0
    tenant_provisioning_lease_seconds: int = 120

    def is_legacy_tinylm_enabled(self) -> bool:
        """Return False automatically when Gemini mode + key are configured unless explicitly enabled."""
        if self.enable_legacy_generate is not None:
            return bool(self.enable_legacy_generate)
        if self.llm_provider == "gemini" and bool(self.gemini_api_key):
            return False
        return True

    def validate(self) -> None:
        if not isinstance(self.host, str) or not self.host.strip():
            raise ValueError(f"Invalid host: {self.host!r}.")
        _require_non_bool_int("port", self.port, minimum=1, maximum=65535)
        if not isinstance(self.device, str) or self.device.lower() != "cpu":
            raise ValueError(f"Backend supports CPU execution only, got device={self.device!r}.")
        if self.tokenizer_type not in {"auto", "bpe", "character"}:
            raise ValueError(f"Unsupported tokenizer_type: {self.tokenizer_type!r}.")
        _require_non_bool_int("max_allowed_tokens", self.max_allowed_tokens, minimum=1, maximum=512)
        _require_non_bool_int("max_prompt_chars", self.max_prompt_chars, minimum=1, maximum=32_000)
        _require_non_bool_int("max_request_bytes", self.max_request_bytes, minimum=256, maximum=1_048_576)
        _require_non_bool_int("max_concurrent_requests", self.max_concurrent_requests, minimum=1, maximum=64)
        _parse_origins(self.allowed_origins)
        if not isinstance(self.fail_fast_on_startup, bool):
            raise ValueError(f"'fail_fast_on_startup' must be bool, got {self.fail_fast_on_startup!r}.")
        if self.database_url is not None and (not isinstance(self.database_url, str) or not self.database_url.strip()):
            raise ValueError("'database_url' must be None or a non-empty database URL string.")
        if self.jwt_secret is not None and (not isinstance(self.jwt_secret, str) or len(self.jwt_secret.strip()) < 32):
            raise ValueError("'jwt_secret' must be at least 32 characters long when configured.")
        _require_non_bool_int("access_token_expire_minutes", self.access_token_expire_minutes, minimum=1, maximum=1440)
        _require_non_bool_int("refresh_token_expire_days", self.refresh_token_expire_days, minimum=1, maximum=90)
        _require_non_bool_int("invitation_token_expire_hours", self.invitation_token_expire_hours, minimum=1, maximum=168)
        if (
            not isinstance(self.frontend_base_url, str)
            or not (
                self.frontend_base_url.strip().startswith("http://")
                or self.frontend_base_url.strip().startswith("https://")
            )
        ):
            raise ValueError(f"'frontend_base_url' must start with http:// or https://, got {self.frontend_base_url!r}.")
        if not isinstance(self.cookie_secure, bool):
            raise ValueError(f"'cookie_secure' must be bool, got {self.cookie_secure!r}.")
        if not isinstance(self.expose_dev_invite_url, bool):
            raise ValueError(f"'expose_dev_invite_url' must be bool, got {self.expose_dev_invite_url!r}.")
        _require_non_bool_int("login_max_attempts", self.login_max_attempts, minimum=1, maximum=100)
        _require_non_bool_int("login_window_seconds", self.login_window_seconds, minimum=1, maximum=86_400)
        if self.document_storage_provider not in {"local", "cloudflare_r2", "neon_db"}:
            raise ValueError(f"Unsupported document_storage_provider: {self.document_storage_provider!r}.")
        if not isinstance(self.local_document_storage_dir, str) or not self.local_document_storage_dir.strip():
            raise ValueError("'local_document_storage_dir' must be a non-empty path string.")
        _require_non_bool_int("max_upload_file_bytes", self.max_upload_file_bytes, minimum=1024, maximum=50 * 1024 * 1024)
        if self.embedding_provider not in {"deterministic", "gemini"}:
            raise ValueError(f"Unsupported embedding_provider: {self.embedding_provider!r}.")
        _require_non_bool_int("embedding_dimension", self.embedding_dimension, minimum=64, maximum=3072)
        _require_non_bool_int("chunk_size", self.chunk_size, minimum=50, maximum=8000)
        _require_non_bool_int("chunk_overlap", self.chunk_overlap, minimum=0, maximum=self.chunk_size - 1)
        if self.llm_provider not in {"gemini", "tinylm"}:
            raise ValueError(f"Unsupported llm_provider: {self.llm_provider!r}.")
        if not isinstance(self.gemini_model, str) or not self.gemini_model.strip():
            raise ValueError("'gemini_model' must be a non-empty model identifier.")
        if (
            isinstance(self.gemini_timeout_seconds, bool)
            or not isinstance(self.gemini_timeout_seconds, (int, float))
            or not math.isfinite(float(self.gemini_timeout_seconds))
            or not (1.0 <= float(self.gemini_timeout_seconds) <= 120.0)
        ):
            raise ValueError(f"'gemini_timeout_seconds' must be in [1.0, 120.0], got {self.gemini_timeout_seconds!r}.")
        _require_non_bool_int("max_output_tokens", self.max_output_tokens, minimum=32, maximum=8192)
        _require_non_bool_int("rag_top_k", self.rag_top_k, minimum=1, maximum=20)
        if (
            isinstance(self.rag_min_similarity, bool)
            or not isinstance(self.rag_min_similarity, (int, float))
            or not math.isfinite(float(self.rag_min_similarity))
            or not (-1.0 <= float(self.rag_min_similarity) <= 1.0)
        ):
            raise ValueError(f"'rag_min_similarity' must be in [-1.0, 1.0], got {self.rag_min_similarity!r}.")
        if (
            isinstance(self.rag_semantic_min_similarity, bool)
            or not isinstance(self.rag_semantic_min_similarity, (int, float))
            or not math.isfinite(float(self.rag_semantic_min_similarity))
            or not (-1.0 <= float(self.rag_semantic_min_similarity) <= 1.0)
        ):
            raise ValueError(
                f"'rag_semantic_min_similarity' must be in [-1.0, 1.0], got {self.rag_semantic_min_similarity!r}."
            )
        _parse_trusted_proxies(self.trusted_proxy_ips)
        if self.enable_legacy_generate is not None and not isinstance(self.enable_legacy_generate, bool):
            raise ValueError(
                f"'enable_legacy_generate' must be bool or None, got {self.enable_legacy_generate!r}."
            )
        _require_non_bool_int("rag_max_context_chars", self.rag_max_context_chars, minimum=100, maximum=32_000)
        _require_non_bool_int("chat_max_question_chars", self.chat_max_question_chars, minimum=10, maximum=16_000)
        _require_non_bool_int("chat_rate_limit_max_requests", self.chat_rate_limit_max_requests, minimum=1, maximum=1000)
        _require_non_bool_int("chat_rate_limit_window_seconds", self.chat_rate_limit_window_seconds, minimum=1, maximum=3600)
        if not isinstance(self.memory_enabled, bool):
            raise ValueError(f"'memory_enabled' must be a bool, got {self.memory_enabled!r}.")
        if not isinstance(self.memory_classifier_use_llm, bool):
            raise ValueError(f"'memory_classifier_use_llm' must be a bool, got {self.memory_classifier_use_llm!r}.")
        if not isinstance(self.memory_context_allow_external_llm, bool):
            raise ValueError(
                f"'memory_context_allow_external_llm' must be a bool, got {self.memory_context_allow_external_llm!r}."
            )
        _require_non_bool_int(
            "memory_api_daily_calls_per_employee_limit",
            self.memory_api_daily_calls_per_employee_limit,
            minimum=0,
            maximum=100_000,
        )
        _require_non_bool_int(
            "memory_api_daily_calls_global_limit",
            self.memory_api_daily_calls_global_limit,
            minimum=0,
            maximum=1_000_000,
        )
        if not isinstance(self.memory_collection_name, str) or not re.fullmatch(
            r"[a-zA-Z_][a-zA-Z0-9_]{0,62}", self.memory_collection_name.strip()
        ):
            raise ValueError(
                "'memory_collection_name' must be a safe SQL identifier (letters, digits, underscores)."
            )
        _require_non_bool_int("memory_top_k", self.memory_top_k, minimum=1, maximum=20)
        if (
            isinstance(self.memory_min_score, bool)
            or not isinstance(self.memory_min_score, (int, float))
            or not math.isfinite(float(self.memory_min_score))
            or not (0.0 <= float(self.memory_min_score) <= 1.0)
        ):
            raise ValueError(f"'memory_min_score' must be in [0.0, 1.0], got {self.memory_min_score!r}.")
        _require_non_bool_int(
            "temporary_memory_default_days",
            self.temporary_memory_default_days,
            minimum=1,
            maximum=30,
        )
        _require_non_bool_int(
            "temporary_memory_top_k",
            self.temporary_memory_top_k,
            minimum=1,
            maximum=20,
        )
        if not isinstance(self.temporary_memory_cleanup_on_read, bool):
            raise ValueError(
                f"'temporary_memory_cleanup_on_read' must be a bool, got {self.temporary_memory_cleanup_on_read!r}."
            )
        if self.neon_api_key is not None and (not isinstance(self.neon_api_key, str) or not self.neon_api_key.strip()):
            raise ValueError("'neon_api_key' must be None or a non-empty key string.")
        validate_neon_api_base_url(self.neon_api_base_url)
        _require_non_bool_int("neon_pg_version", self.neon_pg_version, minimum=14, maximum=18)
        if (
            isinstance(self.neon_timeout_seconds, bool)
            or not isinstance(self.neon_timeout_seconds, (int, float))
            or not math.isfinite(float(self.neon_timeout_seconds))
            or not (1.0 <= float(self.neon_timeout_seconds) <= 120.0)
        ):
            raise ValueError(f"'neon_timeout_seconds' must be in [1.0, 120.0], got {self.neon_timeout_seconds!r}.")
        if self.tenant_secret_encryption_key is not None and (
            not isinstance(self.tenant_secret_encryption_key, str)
            or len(self.tenant_secret_encryption_key.strip()) < 32
        ):
            raise ValueError("'tenant_secret_encryption_key' must be at least 32 characters long when configured.")
        _require_non_bool_int(
            "tenant_pool_max_cached_clients", self.tenant_pool_max_cached_clients, minimum=1, maximum=256
        )
        _require_non_bool_int("tenant_db_pool_size", self.tenant_db_pool_size, minimum=1, maximum=10)
        _require_non_bool_int("tenant_db_max_overflow", self.tenant_db_max_overflow, minimum=0, maximum=10)
        if (
            isinstance(self.neon_readiness_timeout_seconds, bool)
            or not isinstance(self.neon_readiness_timeout_seconds, (int, float))
            or not math.isfinite(float(self.neon_readiness_timeout_seconds))
            or not (0.1 <= float(self.neon_readiness_timeout_seconds) <= 300.0)
        ):
            raise ValueError(
                "'neon_readiness_timeout_seconds' must be in [0.1, 300.0], "
                f"got {self.neon_readiness_timeout_seconds!r}."
            )
        if (
            isinstance(self.neon_readiness_poll_interval_seconds, bool)
            or not isinstance(self.neon_readiness_poll_interval_seconds, (int, float))
            or not math.isfinite(float(self.neon_readiness_poll_interval_seconds))
            or not (0.01 <= float(self.neon_readiness_poll_interval_seconds) <= 30.0)
        ):
            raise ValueError(
                "'neon_readiness_poll_interval_seconds' must be in [0.01, 30.0], "
                f"got {self.neon_readiness_poll_interval_seconds!r}."
            )
        if not isinstance(self.tenant_auto_provision_on_activation, bool):
            raise ValueError(
                "'tenant_auto_provision_on_activation' must be a bool, "
                f"got {self.tenant_auto_provision_on_activation!r}."
            )
        if not isinstance(self.tenant_provisioning_dispatcher_enabled, bool):
            raise ValueError(
                "'tenant_provisioning_dispatcher_enabled' must be a bool, "
                f"got {self.tenant_provisioning_dispatcher_enabled!r}."
            )
        if (
            isinstance(self.tenant_provisioning_dispatch_interval_seconds, bool)
            or not isinstance(self.tenant_provisioning_dispatch_interval_seconds, (int, float))
            or not math.isfinite(float(self.tenant_provisioning_dispatch_interval_seconds))
            or not (0.02 <= float(self.tenant_provisioning_dispatch_interval_seconds) <= 3600.0)
        ):
            raise ValueError(
                "'tenant_provisioning_dispatch_interval_seconds' must be in [0.02, 3600.0], "
                f"got {self.tenant_provisioning_dispatch_interval_seconds!r}."
            )
        _require_non_bool_int(
            "tenant_provisioning_lease_seconds",
            self.tenant_provisioning_lease_seconds,
            minimum=5,
            maximum=3600,
        )
        self.default_generation.validate(max_allowed_tokens=self.max_allowed_tokens)


def load_backend_settings(config_path: str | Path | None = None) -> BackendSettings:
    """Load backend settings from root `.env`, configs/backend.json (if present), and env vars."""
    load_project_dotenv()
    env_cfg_path = os.environ.get("TINYLM_BACKEND_CONFIG")
    raw: dict[str, Any] = {}

    if config_path is not None:
        cfg_file = Path(config_path)
        if not cfg_file.is_file():
            raise FileNotFoundError(f"Backend config file not found: {cfg_file}")
        raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    elif env_cfg_path:
        cfg_file = Path(env_cfg_path)
        if not cfg_file.is_file():
            raise FileNotFoundError(f"TINYLM_BACKEND_CONFIG file not found: {cfg_file}")
        raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    elif DEFAULT_BACKEND_CONFIG_PATH.is_file():
        raw = json.loads(DEFAULT_BACKEND_CONFIG_PATH.read_text(encoding="utf-8"))

    if not isinstance(raw, dict):
        raise ValueError("Backend configuration JSON must be an object.")

    raw_gen = dict(raw.get("default_generation") or {})
    defaults = DefaultGenerationSettings(
        max_new_tokens=raw_gen.get("max_new_tokens", 120),
        temperature=raw_gen.get("temperature", 0.8),
        top_k=raw_gen.get("top_k", 40),
        top_p=raw_gen.get("top_p", 0.9),
        greedy=raw_gen.get("greedy", False),
        seed=raw_gen.get("seed", 42),
    )

    if "TINYLM_DEFAULT_MAX_NEW_TOKENS" in os.environ:
        defaults = DefaultGenerationSettings(
            max_new_tokens=_parse_int_env("TINYLM_DEFAULT_MAX_NEW_TOKENS", os.environ["TINYLM_DEFAULT_MAX_NEW_TOKENS"]),
            temperature=defaults.temperature,
            top_k=defaults.top_k,
            top_p=defaults.top_p,
            greedy=defaults.greedy,
            seed=defaults.seed,
        )
    if "TINYLM_DEFAULT_TEMPERATURE" in os.environ:
        defaults = DefaultGenerationSettings(
            max_new_tokens=defaults.max_new_tokens,
            temperature=_parse_float_env("TINYLM_DEFAULT_TEMPERATURE", os.environ["TINYLM_DEFAULT_TEMPERATURE"]),
            top_k=defaults.top_k,
            top_p=defaults.top_p,
            greedy=defaults.greedy,
            seed=defaults.seed,
        )
    if "TINYLM_DEFAULT_TOP_K" in os.environ:
        raw_k = os.environ["TINYLM_DEFAULT_TOP_K"].strip()
        defaults = DefaultGenerationSettings(
            max_new_tokens=defaults.max_new_tokens,
            temperature=defaults.temperature,
            top_k=None if raw_k.lower() in {"none", "null"} else _parse_int_env("TINYLM_DEFAULT_TOP_K", raw_k),
            top_p=defaults.top_p,
            greedy=defaults.greedy,
            seed=defaults.seed,
        )
    if "TINYLM_DEFAULT_TOP_P" in os.environ:
        raw_p = os.environ["TINYLM_DEFAULT_TOP_P"].strip()
        defaults = DefaultGenerationSettings(
            max_new_tokens=defaults.max_new_tokens,
            temperature=defaults.temperature,
            top_k=defaults.top_k,
            top_p=None if raw_p.lower() in {"none", "null"} else _parse_float_env("TINYLM_DEFAULT_TOP_P", raw_p),
            greedy=defaults.greedy,
            seed=defaults.seed,
        )
    if "TINYLM_DEFAULT_GREEDY" in os.environ:
        defaults = DefaultGenerationSettings(
            max_new_tokens=defaults.max_new_tokens,
            temperature=defaults.temperature,
            top_k=defaults.top_k,
            top_p=defaults.top_p,
            greedy=_parse_bool("TINYLM_DEFAULT_GREEDY", os.environ["TINYLM_DEFAULT_GREEDY"]),
            seed=defaults.seed,
        )
    if "TINYLM_DEFAULT_SEED" in os.environ:
        raw_seed = os.environ["TINYLM_DEFAULT_SEED"].strip()
        defaults = DefaultGenerationSettings(
            max_new_tokens=defaults.max_new_tokens,
            temperature=defaults.temperature,
            top_k=defaults.top_k,
            top_p=defaults.top_p,
            greedy=defaults.greedy,
            seed=None if raw_seed.lower() in {"none", "null"} else _parse_int_env("TINYLM_DEFAULT_SEED", raw_seed),
        )

    origins_raw = (
        os.environ.get("TINYLM_ALLOWED_ORIGINS")
        or os.environ.get("CORS_ALLOWED_ORIGINS")
        or raw.get("allowed_origins", DEFAULT_ALLOWED_ORIGINS)
    )
    merges_env = os.environ.get("TINYLM_MERGES_PATH")
    merges_val = merges_env if merges_env is not None else raw.get("merges_path")
    if isinstance(merges_val, str) and not merges_val.strip():
        merges_val = None

    raw_db_url = os.environ.get("DATABASE_URL")
    db_url = raw_db_url.strip() if isinstance(raw_db_url, str) and raw_db_url.strip() else None

    raw_jwt = os.environ.get("JWT_SECRET")
    jwt_secret = raw_jwt.strip() if isinstance(raw_jwt, str) and raw_jwt.strip() else None

    settings = BackendSettings(
        host=os.environ.get("TINYLM_HOST", raw.get("host", "127.0.0.1")).strip(),
        port=(
            _parse_int_env("TINYLM_PORT", os.environ["TINYLM_PORT"])
            if "TINYLM_PORT" in os.environ
            else (
                _parse_int_env("PORT", os.environ["PORT"])
                if "PORT" in os.environ
                else raw.get("port", 8000)
            )
    ),
        checkpoint_path=os.environ.get("TINYLM_CHECKPOINT_PATH", raw.get("checkpoint_path", "checkpoints/bpe_512/best.pt")),
        vocab_path=os.environ.get("TINYLM_VOCAB_PATH", raw.get("vocab_path", "tokenizer/bpe_vocab.json")),
        merges_path=merges_val,
        tokenizer_type=os.environ.get("TINYLM_TOKENIZER_TYPE", raw.get("tokenizer_type", "auto")),
        device=os.environ.get("TINYLM_DEVICE", raw.get("device", "cpu")),
        max_allowed_tokens=(
            _parse_int_env("TINYLM_MAX_ALLOWED_TOKENS", os.environ["TINYLM_MAX_ALLOWED_TOKENS"])
            if "TINYLM_MAX_ALLOWED_TOKENS" in os.environ
            else raw.get("max_allowed_tokens", 512)
        ),
        max_prompt_chars=(
            _parse_int_env("TINYLM_MAX_PROMPT_CHARS", os.environ["TINYLM_MAX_PROMPT_CHARS"])
            if "TINYLM_MAX_PROMPT_CHARS" in os.environ
            else raw.get("max_prompt_chars", 4000)
        ),
        max_request_bytes=(
            _parse_int_env("TINYLM_MAX_REQUEST_BYTES", os.environ["TINYLM_MAX_REQUEST_BYTES"])
            if "TINYLM_MAX_REQUEST_BYTES" in os.environ
            else raw.get("max_request_bytes", 16384)
        ),
        max_concurrent_requests=(
            _parse_int_env("TINYLM_MAX_CONCURRENT_REQUESTS", os.environ["TINYLM_MAX_CONCURRENT_REQUESTS"])
            if "TINYLM_MAX_CONCURRENT_REQUESTS" in os.environ
            else raw.get("max_concurrent_requests", 4)
        ),
        allowed_origins=_parse_origins(origins_raw),
        default_generation=defaults,
        fail_fast_on_startup=(
            _parse_bool("TINYLM_FAIL_FAST_ON_STARTUP", os.environ["TINYLM_FAIL_FAST_ON_STARTUP"])
            if "TINYLM_FAIL_FAST_ON_STARTUP" in os.environ
            else _parse_bool("fail_fast_on_startup", raw.get("fail_fast_on_startup", False))
        ),
        database_url=db_url,
        jwt_secret=jwt_secret,
        access_token_expire_minutes=(
            _parse_int_env("ACCESS_TOKEN_EXPIRE_MINUTES", os.environ["ACCESS_TOKEN_EXPIRE_MINUTES"])
            if "ACCESS_TOKEN_EXPIRE_MINUTES" in os.environ
            else raw.get("access_token_expire_minutes", 15)
        ),
        refresh_token_expire_days=(
            _parse_int_env("REFRESH_TOKEN_EXPIRE_DAYS", os.environ["REFRESH_TOKEN_EXPIRE_DAYS"])
            if "REFRESH_TOKEN_EXPIRE_DAYS" in os.environ
            else raw.get("refresh_token_expire_days", 7)
        ),
        invitation_token_expire_hours=(
            _parse_int_env("INVITATION_TOKEN_EXPIRE_HOURS", os.environ["INVITATION_TOKEN_EXPIRE_HOURS"])
            if "INVITATION_TOKEN_EXPIRE_HOURS" in os.environ
            else raw.get("invitation_token_expire_hours", 72)
        ),
        frontend_base_url=os.environ.get("FRONTEND_BASE_URL", raw.get("frontend_base_url", "http://localhost:5173")).strip().rstrip("/"),
        cookie_secure=(
            _parse_bool("COOKIE_SECURE", os.environ["COOKIE_SECURE"])
            if "COOKIE_SECURE" in os.environ
            else _parse_bool("cookie_secure", raw.get("cookie_secure", False))
        ),
        expose_dev_invite_url=(
            _parse_bool("EXPOSE_DEV_INVITE_URL", os.environ["EXPOSE_DEV_INVITE_URL"])
            if "EXPOSE_DEV_INVITE_URL" in os.environ
            else _parse_bool("expose_dev_invite_url", raw.get("expose_dev_invite_url", False))
        ),
        login_max_attempts=(
            _parse_int_env("LOGIN_MAX_ATTEMPTS", os.environ["LOGIN_MAX_ATTEMPTS"])
            if "LOGIN_MAX_ATTEMPTS" in os.environ
            else raw.get("login_max_attempts", 5)
        ),
        login_window_seconds=(
            _parse_int_env("LOGIN_WINDOW_SECONDS", os.environ["LOGIN_WINDOW_SECONDS"])
            if "LOGIN_WINDOW_SECONDS" in os.environ
            else raw.get("login_window_seconds", 300)
        ),
        document_storage_provider=os.environ.get(
            "DOCUMENT_STORAGE_PROVIDER", raw.get("document_storage_provider", "local")
        ).strip(),
        local_document_storage_dir=os.environ.get(
            "LOCAL_DOCUMENT_STORAGE_DIR", raw.get("local_document_storage_dir", "data/document_store")
        ).strip(),
        max_upload_file_bytes=(
            _parse_int_env("MAX_UPLOAD_FILE_BYTES", os.environ["MAX_UPLOAD_FILE_BYTES"])
            if "MAX_UPLOAD_FILE_BYTES" in os.environ
            else raw.get("max_upload_file_bytes", 15 * 1024 * 1024)
        ),
        r2_endpoint_url=os.environ.get("R2_ENDPOINT_URL") or None,
        r2_bucket_name=os.environ.get("R2_BUCKET_NAME") or None,
        r2_access_key_id=os.environ.get("R2_ACCESS_KEY_ID") or None,
        r2_secret_access_key=os.environ.get("R2_SECRET_ACCESS_KEY") or None,
        embedding_provider=os.environ.get(
            "EMBEDDING_PROVIDER", raw.get("embedding_provider", "deterministic")
        ).strip(),
        embedding_dimension=(
            _parse_int_env("EMBEDDING_DIMENSION", os.environ["EMBEDDING_DIMENSION"])
            if "EMBEDDING_DIMENSION" in os.environ
            else raw.get("embedding_dimension", 768)
        ),
        gemini_api_key=os.environ.get("GEMINI_API_KEY") or None,
        gemini_embedding_model=os.environ.get(
            "GEMINI_EMBEDDING_MODEL", raw.get("gemini_embedding_model", "gemini-embedding-001")
        ).strip(),
        chunk_size=(
            _parse_int_env("CHUNK_SIZE", os.environ["CHUNK_SIZE"])
            if "CHUNK_SIZE" in os.environ
            else raw.get("chunk_size", 500)
        ),
        chunk_overlap=(
            _parse_int_env("CHUNK_OVERLAP", os.environ["CHUNK_OVERLAP"])
            if "CHUNK_OVERLAP" in os.environ
            else raw.get("chunk_overlap", 100)
        ),
        llm_provider=os.environ.get("LLM_PROVIDER", raw.get("llm_provider", "gemini")).strip().lower(),
        gemini_model=os.environ.get("GEMINI_MODEL", raw.get("gemini_model", "gemini-3.5-flash-lite")).strip(),
        gemini_timeout_seconds=(
            _parse_float_env("GEMINI_TIMEOUT_SECONDS", os.environ["GEMINI_TIMEOUT_SECONDS"])
            if "GEMINI_TIMEOUT_SECONDS" in os.environ
            else float(raw.get("gemini_timeout_seconds", 20.0))
        ),
        max_output_tokens=(
            _parse_int_env("MAX_OUTPUT_TOKENS", os.environ["MAX_OUTPUT_TOKENS"])
            if "MAX_OUTPUT_TOKENS" in os.environ
            else raw.get("max_output_tokens", 768)
        ),
        rag_top_k=(
            _parse_int_env("RAG_TOP_K", os.environ["RAG_TOP_K"])
            if "RAG_TOP_K" in os.environ
            else raw.get("rag_top_k", 5)
        ),
        rag_min_similarity=(
            _parse_float_env("RAG_MIN_SIMILARITY", os.environ["RAG_MIN_SIMILARITY"])
            if "RAG_MIN_SIMILARITY" in os.environ
            else float(raw.get("rag_min_similarity", 0.15))
        ),
        rag_semantic_min_similarity=(
            _parse_float_env("RAG_SEMANTIC_MIN_SIMILARITY", os.environ["RAG_SEMANTIC_MIN_SIMILARITY"])
            if "RAG_SEMANTIC_MIN_SIMILARITY" in os.environ
            else float(raw.get("rag_semantic_min_similarity", 0.58))
        ),
        rag_max_context_chars=(
            _parse_int_env("RAG_MAX_CONTEXT_CHARS", os.environ["RAG_MAX_CONTEXT_CHARS"])
            if "RAG_MAX_CONTEXT_CHARS" in os.environ
            else raw.get("rag_max_context_chars", 4000)
        ),
        chat_max_question_chars=(
            _parse_int_env("CHAT_MAX_QUESTION_CHARS", os.environ["CHAT_MAX_QUESTION_CHARS"])
            if "CHAT_MAX_QUESTION_CHARS" in os.environ
            else raw.get("chat_max_question_chars", 2000)
        ),
        chat_rate_limit_max_requests=(
            _parse_int_env("CHAT_RATE_LIMIT_MAX_REQUESTS", os.environ["CHAT_RATE_LIMIT_MAX_REQUESTS"])
            if "CHAT_RATE_LIMIT_MAX_REQUESTS" in os.environ
            else raw.get("chat_rate_limit_max_requests", 20)
        ),
        chat_rate_limit_window_seconds=(
            _parse_int_env("CHAT_RATE_LIMIT_WINDOW_SECONDS", os.environ["CHAT_RATE_LIMIT_WINDOW_SECONDS"])
            if "CHAT_RATE_LIMIT_WINDOW_SECONDS" in os.environ
            else raw.get("chat_rate_limit_window_seconds", 60)
        ),
        enable_legacy_generate=(
            _parse_bool("TINYLM_ENABLE_LEGACY_GENERATE", os.environ["TINYLM_ENABLE_LEGACY_GENERATE"])
            if "TINYLM_ENABLE_LEGACY_GENERATE" in os.environ and os.environ["TINYLM_ENABLE_LEGACY_GENERATE"].strip()
            else (
                _parse_bool("enable_legacy_generate", raw["enable_legacy_generate"])
                if raw.get("enable_legacy_generate") is not None
                else None
            )
        ),
        trusted_proxy_ips=_parse_trusted_proxies(
            os.environ.get("TRUSTED_PROXY_IPS", raw.get("trusted_proxy_ips"))
        ),
        memory_enabled=(
            _parse_bool("MEMORY_ENABLED", os.environ["MEMORY_ENABLED"])
            if "MEMORY_ENABLED" in os.environ and os.environ["MEMORY_ENABLED"].strip()
            else (
                _parse_bool("memory_enabled", raw["memory_enabled"])
                if raw.get("memory_enabled") is not None
                else False
            )
        ),
        memory_classifier_use_llm=(
            _parse_bool("MEMORY_CLASSIFIER_USE_LLM", os.environ["MEMORY_CLASSIFIER_USE_LLM"])
            if "MEMORY_CLASSIFIER_USE_LLM" in os.environ and os.environ["MEMORY_CLASSIFIER_USE_LLM"].strip()
            else _parse_bool("memory_classifier_use_llm", raw.get("memory_classifier_use_llm", False))
        ),
        memory_context_allow_external_llm=(
            _parse_bool("MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM", os.environ["MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM"])
            if "MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM" in os.environ and os.environ["MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM"].strip()
            else _parse_bool("memory_context_allow_external_llm", raw.get("memory_context_allow_external_llm", False))
        ),
        memory_api_daily_calls_per_employee_limit=(
            _parse_int_env("MEMORY_API_DAILY_CALLS_PER_EMPLOYEE_LIMIT", os.environ["MEMORY_API_DAILY_CALLS_PER_EMPLOYEE_LIMIT"])
            if "MEMORY_API_DAILY_CALLS_PER_EMPLOYEE_LIMIT" in os.environ
            else raw.get("memory_api_daily_calls_per_employee_limit", 20)
        ),
        memory_api_daily_calls_global_limit=(
            _parse_int_env("MEMORY_API_DAILY_CALLS_GLOBAL_LIMIT", os.environ["MEMORY_API_DAILY_CALLS_GLOBAL_LIMIT"])
            if "MEMORY_API_DAILY_CALLS_GLOBAL_LIMIT" in os.environ
            else raw.get("memory_api_daily_calls_global_limit", 100)
        ),
        memory_collection_name=os.environ.get(
            "MEMORY_COLLECTION_NAME", raw.get("memory_collection_name", "employee_memories")
        ).strip(),
        memory_top_k=(
            _parse_int_env("MEMORY_TOP_K", os.environ["MEMORY_TOP_K"])
            if "MEMORY_TOP_K" in os.environ
            else raw.get("memory_top_k", 5)
        ),
        memory_min_score=(
            _parse_float_env("MEMORY_MIN_SCORE", os.environ["MEMORY_MIN_SCORE"])
            if "MEMORY_MIN_SCORE" in os.environ
            else float(raw.get("memory_min_score", 0.35))
        ),
        memory_dir=(
            os.environ["MEMORY_DIR"].strip()
            if "MEMORY_DIR" in os.environ and os.environ["MEMORY_DIR"].strip()
            else raw.get("memory_dir")
        ),
        memory_model=(
            os.environ["MEMORY_MODEL"].strip()
            if "MEMORY_MODEL" in os.environ and os.environ["MEMORY_MODEL"].strip()
            else raw.get("memory_model")
        ),
        temporary_memory_default_days=(
            _parse_int_env("TEMPORARY_MEMORY_DEFAULT_DAYS", os.environ["TEMPORARY_MEMORY_DEFAULT_DAYS"])
            if "TEMPORARY_MEMORY_DEFAULT_DAYS" in os.environ
            else raw.get("temporary_memory_default_days", 30)
        ),
        temporary_memory_top_k=(
            _parse_int_env("TEMPORARY_MEMORY_TOP_K", os.environ["TEMPORARY_MEMORY_TOP_K"])
            if "TEMPORARY_MEMORY_TOP_K" in os.environ
            else raw.get("temporary_memory_top_k", 5)
        ),
        temporary_memory_cleanup_on_read=(
            _parse_bool("TEMPORARY_MEMORY_CLEANUP_ON_READ", os.environ["TEMPORARY_MEMORY_CLEANUP_ON_READ"])
            if "TEMPORARY_MEMORY_CLEANUP_ON_READ" in os.environ
            and os.environ["TEMPORARY_MEMORY_CLEANUP_ON_READ"].strip()
            else (
                _parse_bool("temporary_memory_cleanup_on_read", raw["temporary_memory_cleanup_on_read"])
                if raw.get("temporary_memory_cleanup_on_read") is not None
                else True
            )
        ),
        neon_api_key=(
            os.environ["NEON_API_KEY"].strip()
            if "NEON_API_KEY" in os.environ and os.environ["NEON_API_KEY"].strip()
            else raw.get("neon_api_key")
        ),
        neon_api_base_url=os.environ.get(
            "NEON_API_BASE_URL", raw.get("neon_api_base_url", "https://console.neon.tech/api/v2")
        ).strip(),
        neon_org_id=(
            os.environ["NEON_ORG_ID"].strip()
            if "NEON_ORG_ID" in os.environ and os.environ["NEON_ORG_ID"].strip()
            else raw.get("neon_org_id")
        ),
        neon_region_id=(
            os.environ["NEON_REGION_ID"].strip()
            if "NEON_REGION_ID" in os.environ and os.environ["NEON_REGION_ID"].strip()
            else raw.get("neon_region_id")
        ),
        neon_pg_version=(
            _parse_int_env("NEON_PG_VERSION", os.environ["NEON_PG_VERSION"])
            if "NEON_PG_VERSION" in os.environ
            else raw.get("neon_pg_version", 17)
        ),
        neon_timeout_seconds=(
            _parse_float_env("NEON_TIMEOUT_SECONDS", os.environ["NEON_TIMEOUT_SECONDS"])
            if "NEON_TIMEOUT_SECONDS" in os.environ
            else float(raw.get("neon_timeout_seconds", 20.0))
        ),
        neon_readiness_timeout_seconds=(
            _parse_float_env("NEON_READINESS_TIMEOUT_SECONDS", os.environ["NEON_READINESS_TIMEOUT_SECONDS"])
            if "NEON_READINESS_TIMEOUT_SECONDS" in os.environ
            else float(raw.get("neon_readiness_timeout_seconds", 30.0))
        ),
        neon_readiness_poll_interval_seconds=(
            _parse_float_env(
                "NEON_READINESS_POLL_INTERVAL_SECONDS",
                os.environ["NEON_READINESS_POLL_INTERVAL_SECONDS"],
            )
            if "NEON_READINESS_POLL_INTERVAL_SECONDS" in os.environ
            else float(raw.get("neon_readiness_poll_interval_seconds", 0.5))
        ),
        tenant_secret_encryption_key=(
            os.environ["TENANT_SECRET_ENCRYPTION_KEY"].strip()
            if "TENANT_SECRET_ENCRYPTION_KEY" in os.environ
            and os.environ["TENANT_SECRET_ENCRYPTION_KEY"].strip()
            else raw.get("tenant_secret_encryption_key")
        ),
        tenant_pool_max_cached_clients=(
            _parse_int_env("TENANT_POOL_MAX_CACHED_CLIENTS", os.environ["TENANT_POOL_MAX_CACHED_CLIENTS"])
            if "TENANT_POOL_MAX_CACHED_CLIENTS" in os.environ
            else raw.get("tenant_pool_max_cached_clients", 16)
        ),
        tenant_db_pool_size=(
            _parse_int_env("TENANT_DB_POOL_SIZE", os.environ["TENANT_DB_POOL_SIZE"])
            if "TENANT_DB_POOL_SIZE" in os.environ
            else raw.get("tenant_db_pool_size", 1)
        ),
        tenant_db_max_overflow=(
            _parse_int_env("TENANT_DB_MAX_OVERFLOW", os.environ["TENANT_DB_MAX_OVERFLOW"])
            if "TENANT_DB_MAX_OVERFLOW" in os.environ
            else raw.get("tenant_db_max_overflow", 1)
        ),
        tenant_auto_provision_on_activation=(
            _parse_bool(
                "TENANT_AUTO_PROVISION_ON_ACTIVATION",
                os.environ["TENANT_AUTO_PROVISION_ON_ACTIVATION"],
            )
            if "TENANT_AUTO_PROVISION_ON_ACTIVATION" in os.environ
            and os.environ["TENANT_AUTO_PROVISION_ON_ACTIVATION"].strip()
            else (
                _parse_bool(
                    "tenant_auto_provision_on_activation",
                    raw["tenant_auto_provision_on_activation"],
                )
                if raw.get("tenant_auto_provision_on_activation") is not None
                else True
            )
        ),
        tenant_provisioning_dispatcher_enabled=(
            _parse_bool(
                "TENANT_PROVISIONING_DISPATCHER_ENABLED",
                os.environ["TENANT_PROVISIONING_DISPATCHER_ENABLED"],
            )
            if "TENANT_PROVISIONING_DISPATCHER_ENABLED" in os.environ
            and os.environ["TENANT_PROVISIONING_DISPATCHER_ENABLED"].strip()
            else (
                _parse_bool(
                    "tenant_provisioning_dispatcher_enabled",
                    raw["tenant_provisioning_dispatcher_enabled"],
                )
                if raw.get("tenant_provisioning_dispatcher_enabled") is not None
                else False
            )
        ),
        tenant_provisioning_dispatch_interval_seconds=(
            _parse_float_env(
                "TENANT_PROVISIONING_DISPATCH_INTERVAL_SECONDS",
                os.environ["TENANT_PROVISIONING_DISPATCH_INTERVAL_SECONDS"],
            )
            if "TENANT_PROVISIONING_DISPATCH_INTERVAL_SECONDS" in os.environ
            else float(raw.get("tenant_provisioning_dispatch_interval_seconds", 15.0))
        ),
        tenant_provisioning_lease_seconds=(
            _parse_int_env("TENANT_PROVISIONING_LEASE_SECONDS", os.environ["TENANT_PROVISIONING_LEASE_SECONDS"])
            if "TENANT_PROVISIONING_LEASE_SECONDS" in os.environ
            else raw.get("tenant_provisioning_lease_seconds", 120)
        ),
    )
    settings.validate()
    return settings
