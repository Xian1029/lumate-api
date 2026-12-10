"""Application configuration via environment variables."""

import os
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    environment: str = "development"

    # Database (SQLite-only local mode) — defaults to ~/.opentutor/data.db if DATABASE_URL not set
    database_url: str = ""
    redis_url: str = "redis://localhost:6379/0"

    # LLM — primary provider selection
    llm_provider: str = "ollama"  # ollama | openai | anthropic | deepseek | openrouter | gemini | groq | vllm | lmstudio | textgenwebui | custom
    llm_model: str = "llama3.2:3b"
    llm_trust_env: bool = False  # Opt in to HTTP(S)_PROXY for LLM traffic

    # Cloud providers
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    deepseek_api_key: str = ""
    openrouter_api_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""

    # Local inference backends
    ollama_base_url: str = "http://localhost:11434"
    vllm_base_url: str = "http://localhost:8000/v1"
    lmstudio_base_url: str = "http://localhost:1234/v1"
    textgenwebui_base_url: str = "http://localhost:5000/v1"

    # Generic OpenAI-compatible endpoint
    custom_llm_api_key: str = ""
    custom_llm_base_url: str = ""
    custom_llm_model: str = ""

    # LiteLLM integration (opt-in alternative provider)
    use_litellm: bool = False
    litellm_model: str = ""  # Model string for LiteLLM (e.g., "openai/gpt-4o")
    litellm_api_base: str = ""  # Optional custom API base for LiteLLM proxy
    litellm_api_key: str = ""  # Optional API key for LiteLLM proxy

    # Model size routing (agent preference hints)
    llm_model_large: str = ""   # e.g. gpt-4o for teaching/planning agents
    llm_model_small: str = ""   # e.g. gpt-4o-mini for preference/scene agents
    llm_required: bool = False

    # 3-tier model routing (overrides large/small when set)
    llm_model_fast: str = ""       # e.g. gpt-4o-mini — greetings, preferences
    llm_model_standard: str = ""   # e.g. gpt-4o — teaching, exercises
    llm_model_frontier: str = ""   # e.g. o3-mini — planning, code execution

    # Authentication
    auth_enabled: bool = False
    deployment_mode: str = "single_user"  # single_user | multi_user
    jwt_secret_key: str = ""
    csrf_secret_key: str = ""
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 30
    jwt_refresh_token_expire_days: int = 7
    admin_initial_password: str = ""

    # Local Studio integration is opt-in and independent of the AI provider.
    studio_integration_enabled: bool = False
    studio_api_url: str = ""
    studio_public_url: str = ""
    studio_client_id: str = ""
    studio_client_secret: str = ""
    studio_origin: str = ""
    studio_return_url: str = ""
    studio_webhook_secret: str = ""

    # CORS
    # Local launcher may intentionally select another free frontend port.
    # Keep a bounded local range rather than failing CORS after a restart.
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000,http://localhost:3001,http://127.0.0.1:3001,http://localhost:3002,http://127.0.0.1:3002,http://localhost:3003,http://127.0.0.1:3003"

    # File Upload
    upload_dir: str = "./uploads"
    max_upload_size_mb: int = 500
    scrape_fixture_dir: str = ""
    ingestion_max_retry_attempts: int = 3
    provisional_workspace_cleanup_hours: int = 24

    # Embedding
    embedding_mode: str = "auto"  # auto | eager | skip
    # auto  = use fast provider if available, skip if only slow local provider
    # eager = always compute embeddings (blocks ingestion if slow)
    # skip  = never compute embeddings (search uses keyword-only fallback)

    # Runtime bootstrap
    app_auto_create_tables: bool = True
    app_auto_seed_system: bool = True
    app_run_scheduler: bool = False
    app_run_activity_engine: bool = False
    ambient_monitor_enabled: bool = True
    enable_experimental_loom: bool = False
    # Smart review is a core learning-space capability. Keep it enabled by
    # default so the UI can never advertise a review session whose endpoint is
    # intentionally forced to return an empty list.
    enable_experimental_lector: bool = True
    enable_experimental_notion_export: bool = False
    enable_experimental_cat: bool = False              # CAT adaptive diagnostic pretest
    enable_experimental_browser: bool = False          # Browser automation (web_search agent tool)
    enable_experimental_vision: bool = False            # Vision/LaTeX OCR service
    voice_enabled: bool = False

    # Rate limiting
    rate_limit_mode: str = "simple"  # "simple" | "cost_aware"
    rate_limit_rpm: int = 120  # requests per minute per IP (simple mode)
    rate_limit_llm_rpm: int = 20  # requests per minute per IP for LLM endpoints
    rate_limit_cost_budget: int = 500  # cost units per minute per IP (cost_aware mode)
    trust_proxy_headers: bool = False  # Trust X-Forwarded-For header (only enable behind a reverse proxy)

    # SSE streaming
    sse_timeout_seconds: int = 300

    # Semantic grading must never stall a whole answer-submit request: the LLM
    # call is bounded and degrades to NEEDS_REVIEW (never wrong) on timeout.
    semantic_grading_timeout_seconds: float = 12.0

    # Parallel execution
    parallel_context_loading: bool = True
    activity_engine_max_concurrency: int = 3
    activity_use_redis_notify: bool = False

    # Web search
    tavily_api_key: str = ""

    # Workspace (agent file operations)
    workspace_max_size_mb: int = 500

    # Code sandbox
    code_sandbox_backend: str = "auto"  # container | auto | process
    code_sandbox_runtime: str = "docker"  # docker | podman
    code_sandbox_timeout_seconds: int = 5
    allow_insecure_process_sandbox: bool = False  # Allows raw subprocess sandbox (no container isolation)

    # Encryption (Fernet key for at-rest encryption of OAuth tokens etc.)
    # Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    encryption_key: str = ""

    # Cognitive load signal weights (sum = 1.0)
    # Source: "Cognitive Load Theory meets Deep Knowledge Tracing" (Nature, 2025)
    # Proportionally normalized from original paper weights to sum to 1.0
    cognitive_load_weight_fatigue: float = 0.16
    cognitive_load_weight_session_length: float = 0.08
    cognitive_load_weight_errors: float = 0.14
    cognitive_load_weight_brevity: float = 0.04
    cognitive_load_weight_help_seeking: float = 0.10
    cognitive_load_weight_quiz_performance: float = 0.10
    cognitive_load_weight_answer_hesitation: float = 0.06
    cognitive_load_weight_nlp_affect: float = 0.10
    cognitive_load_weight_relative_baseline: float = 0.08
    # Clickstream-derived signals (arXiv 2512.20438)
    cognitive_load_weight_wrong_streak: float = 0.05
    cognitive_load_weight_message_gap: float = 0.05
    cognitive_load_weight_repeated_errors: float = 0.04
    cognitive_load_threshold_high: float = 0.6
    cognitive_load_threshold_medium: float = 0.3

    # Cognitive load normalization constants
    cognitive_load_session_messages_norm: float = 40.0     # ~40 messages ≈ 45 min
    cognitive_load_error_count_norm: float = 5.0           # 5+ unmastered errors = max signal
    cognitive_load_brevity_length_norm: float = 100.0      # <100 chars = some signal
    cognitive_load_quiz_accuracy_target: float = 0.7       # Below 70% accuracy = signal
    cognitive_load_hesitation_min_ms: float = 15000.0      # 15s = no signal
    cognitive_load_hesitation_range_ms: float = 45000.0    # 60s+ = full signal
    cognitive_load_nlp_frustration_weight: float = 0.6
    cognitive_load_nlp_confusion_weight: float = 0.4
    cognitive_load_review_reorder_threshold: float = 0.5

    # LECTOR review priority factors
    lector_factor_low_mastery: float = 0.5       # Multiplier for (0.8 - mastery)
    lector_factor_never_practiced: float = 0.3   # Bonus for unpracticed concepts
    lector_factor_time_decay: float = 0.3        # Memory decay weight
    lector_factor_prerequisite: float = 0.2      # Weak prerequisite boost
    lector_factor_confusion: float = 0.1         # Confusion pair boost
    lector_mastery_threshold: float = 0.8        # Below this = needs review
    lector_prerequisite_threshold: float = 0.5   # Prereq mastery alert level
    lector_confusion_threshold: float = 0.6      # Confusion pair mastery alert
    lector_factor_interference: float = 0.15    # Proactive interference matrix weight (LECTOR paper)

    # LOOM knowledge graph parameters
    loom_fusion_similarity_threshold: float = 0.85  # Graphusion concept dedup threshold
    loom_interference_similarity_threshold: float = 0.6  # LECTOR interference matrix threshold
    loom_interference_top_n: int = 20            # Max interference pairs per course
    loom_consolidation_threshold: float = 0.85   # All prereqs must exceed this for consolidation
    loom_consolidation_parent_boost: float = 0.1 # Mastery boost when prereq group mastered
    loom_consolidation_stability_multiplier: float = 1.5  # Extend stability of mastered prereqs

    # BKT mastery parameters (pyBKT paper)
    bkt_default_p_learn: float = 0.10            # Learning transition probability
    bkt_default_slip: float = 0.10               # Default slip probability

    # FIRe bidirectional propagation (GKT paper)
    fire_doubt_per_depth: float = 0.03           # Doubt propagation per depth on incorrect

    # Logging
    log_file: str = ""  # Path to log file; empty = stdout only
    log_max_bytes: int = 10_485_760  # 10 MB
    log_backup_count: int = 5

    @staticmethod
    def _split_csv(value: str) -> list[str]:
        return [item.strip() for item in value.split(",") if item.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        if self.cors_origins.strip() == "*":
            return ["*"]
        return self._split_csv(self.cors_origins)

    @model_validator(mode="after")
    def _resolve_database_url(self):
        """Resolve database URL in SQLite-only local mode.

        - Empty/unset DATABASE_URL → SQLite at ~/.opentutor/data.db (lazy dir creation)
        - DATABASE_URL must be a sqlite URL when explicitly set
        """
        if not self.database_url:
            data_dir = Path.home() / ".opentutor"
            data_dir.mkdir(parents=True, exist_ok=True)
            self.database_url = f"sqlite+aiosqlite:///{data_dir / 'data.db'}"
        elif self.database_url.startswith("sqlite"):
            for prefix in ("sqlite+aiosqlite:///", "sqlite:///"):
                if self.database_url.startswith(prefix):
                    sqlite_path = self.database_url[len(prefix):]
                    if sqlite_path.startswith("~"):
                        self.database_url = f"{prefix}{Path(sqlite_path).expanduser()}"
                    break
        else:
            raise ValueError(
                "SQLite-only local mode requires DATABASE_URL to be empty or start with sqlite"
            )
        return self

    @model_validator(mode="after")
    def _validate_security(self):
        import logging as _logging

        _log = _logging.getLogger("opentutor.config")

        # CSRF signing is independent of JWT authentication.  Preserve the
        # legacy JWT key as a fallback for existing local installations.
        if not self.csrf_secret_key:
            import secrets as _secrets
            self.csrf_secret_key = self.jwt_secret_key or _secrets.token_hex(32)

        if self.auth_enabled:
            if len(self.jwt_secret_key) < 32:
                raise ValueError(
                    "jwt_secret_key must be at least 32 characters when auth is enabled"
                )
            if self.deployment_mode == "multi_user" and not self.encryption_key:
                raise ValueError("ENCRYPTION_KEY is required when DEPLOYMENT_MODE=multi_user")
        else:
            if self.deployment_mode != "single_user":
                raise ValueError(
                    "AUTH_ENABLED=false requires DEPLOYMENT_MODE=single_user."
                )
            _log.warning(
                "SECURITY WARNING: auth_enabled=False (single-user mode). "
                "Anyone who can reach the web app can access its shared data. "
                "Restrict access at the reverse proxy or network boundary.",
            )

        if self.environment in ("production", "staging"):
            if self.auth_enabled and len(os.environ.get("JWT_SECRET_KEY", "")) < 32:
                raise ValueError(
                    "JWT_SECRET_KEY must be explicitly set (>= 32 chars) in production with auth enabled"
                )
            csrf_env_key = os.environ.get("CSRF_SECRET_KEY", "")
            if len(csrf_env_key) < 32 or csrf_env_key.startswith("replace-with-"):
                raise ValueError("CSRF_SECRET_KEY must be explicitly set (>= 32 chars) in production/staging")
            if "REDACTED_DEV_PASSWORD" in self.database_url:
                raise ValueError(
                    "Default database password must be changed in production"
                )
            if not self.encryption_key:
                raise ValueError(
                    "ENCRYPTION_KEY is required in production for at-rest encryption "
                    "of sensitive data (OAuth tokens, etc.). Generate one with: "
                    "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
                )
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


# Runtime persistence only overrides LLM fields, never deployment security.
_runtime_file = os.environ.get("LOCAL_ENV_FILE", "")
if _runtime_file:
    from dotenv import dotenv_values
    _runtime_keys = {
        "LLM_PROVIDER", "LLM_MODEL", "LLM_REQUIRED", "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", "OPENROUTER_API_KEY",
        "GEMINI_API_KEY", "GROQ_API_KEY", "OLLAMA_BASE_URL", "VLLM_BASE_URL",
        "LMSTUDIO_BASE_URL", "TEXTGENWEBUI_BASE_URL",
        "STUDIO_INTEGRATION_ENABLED", "STUDIO_API_URL", "STUDIO_PUBLIC_URL",
        "STUDIO_CLIENT_ID", "STUDIO_ORIGIN", "STUDIO_RETURN_URL",
    }
    for _key, _value in dotenv_values(_runtime_file, interpolate=False).items():
        if _key in _runtime_keys and _value is not None:
            os.environ[_key] = _value

settings = Settings()
