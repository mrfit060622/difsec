"""Application settings, loaded once from environment/.env via pydantic-settings.

No other module should read os.environ directly — this is the single seam for configuration,
which is what keeps provider/model choice and DB backend swappable without touching business logic.

Credentials (see CREDENTIAL_SETTINGS_FIELDS below): get_settings() overlays any value found in
the encrypted `credenciais` table on top of the env-sourced default, so a credential managed via
`scripts/manage_credentials.py` takes priority over — but does not require removing — its .env
entry. See docs/decisions/0022-credential-storage-dpapi-encrypted-database.md.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Módulo 12 (Multi Providers): which AIProvider implementation container.get_ai_provider()
    # constructs — platform-wide, not per-specialist (see docs/decisions ADR-0008's rejection of
    # a per-specialist AIProviderRegistry as speculative; a second provider existing doesn't by
    # itself create a confirmed per-specialist use case).
    ai_provider: str = "anthropic"

    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5"
    openai_model: str = "gpt-4o"

    # ADR-0027: only read when ai_provider == "claude_bridge" (local claude_sdk/ bridge).
    claude_bridge_url: str = "http://127.0.0.1:8765"
    # Real incident (2026-10-08, demanda #26): a code-reviewer call took 604s to fail — both the
    # original attempt and the one retry (specialist_runner._complete_with_retry) hit the old
    # 300s ceiling back to back. 300s already undershot this provider's own documented latency
    # ("routinely takes 1-4 minutes per call", see mentor_review_timeout_seconds's comment below) —
    # 600s gives real headroom before a merely slow call gets killed as if it were broken.
    claude_bridge_timeout_seconds: float = 600.0
    # Where the bridge lives; the app starts it there together with itself (bridge_launcher.py).
    claude_bridge_dir: Path = Path("./claude_sdk")

    database_url: str = "sqlite:///./data/psycortex.db"

    projects_root: Path = Path("./projects")
    docs_output_dir: Path = Path("./data/generated_docs")
    # Módulo de Implantação (ADR-0038): full-file artifacts a demand changed, materialized once
    # the demand is approved — one folder per project per demand
    # ({demand_artifacts_root}/{project_slug}/{demand_id}/{file_path}), which is what makes "only
    # this demand's files" true at deploy time without any filtering logic. See
    # application/demand_artifact_service.py.
    demand_artifacts_root: Path = Path("./data/demand_artifacts")

    committee_round_cap: int = 2

    # AI cost-orchestration Etapa D (ADR-0020): off by default — today's full-convocation behavior
    # is unchanged until this is explicitly turned on, so cost/quality can be compared deliberately
    # rather than silently shifting for every demand the moment this Etapa ships.
    committee_selective_triage_enabled: bool = False

    # AI cost-orchestration Etapa E (ADR-0021): how long application/audit_service.py waits for a
    # submitted Batch API job before giving up and falling back to synchronous execution for
    # whatever hasn't completed yet. 5 minutes — a typical audit roster (4-5 specialists) usually
    # finishes well within this in practice, but there's no SLA below Anthropic's 24h guarantee.
    audit_batch_poll_interval_seconds: float = 10.0
    audit_batch_poll_timeout_seconds: float = 300.0

    # Modo Mentor (post-delivery explanation + quiz): how long
    # application/mentor_review_service.py waits for the Technical Mentor's quiz-generation call
    # before giving up. Hard-enforced (a ThreadPoolExecutor future, not just a hope) — the demand
    # is already closed by the time this runs, so a slow/hanging call must never be allowed to
    # linger; a timeout here just means the review screen doesn't appear this time. 180s, not the
    # original 20s: that assumed a direct API call (a few seconds); AI_PROVIDER=claude_bridge
    # (ADR-0027) routinely takes 1-4 minutes per call, so 20s guaranteed a timeout every time.
    # Since this runs in the background with no user waiting on it, a longer timeout costs
    # nothing — 180s comfortably covers the bridge's observed latency without exceeding its own
    # claude_bridge_timeout_seconds (300s) by much.
    mentor_review_timeout_seconds: float = 180.0

    # Graphiti — unified memory/knowledge graph layer (Neo4j backend + Anthropic extraction LLM).
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = ""
    # Graphiti's Neo4jDriver always queries a named database (default "neo4j"). Newer AuraDB
    # instances name their single database after the instance id instead — set this to match.
    neo4j_database: str = "neo4j"

    # Anthropic has no embeddings API — Graphiti needs a separate embedder for semantic search.
    openai_api_key: str = ""

    # Módulo 14 (Integrações): GitHub ("owner/repo") or Azure DevOps (full repo URL) as a
    # repository source, resolved by RepositorySource into a local shallow clone under
    # repo_cache_dir — the Context Engine never sees a difference. See
    # infrastructure/vcs/git_repository_source.py for how the two are told apart.
    github_token: str = ""
    azure_devops_pat: str = ""
    repo_cache_dir: Path = Path("./data/repo_cache")

    # Shared secret for the inbound Azure DevOps PR webhook (interface/api/routes_webhooks.py) —
    # a deliberately separate credential from azure_devops_pat above: this one authenticates
    # Azure DevOps calling *into* this app, the PAT authenticates this app calling *out* to Azure
    # DevOps. Empty means the webhook route always 404s, same "empty = off" convention as
    # auth_password. Embedded in the webhook URL itself (no custom header support needed on the
    # Azure DevOps Service Hooks side) — see that route's own docstring for why.
    azure_devops_webhook_secret: str = ""

    # PLANO-DIFSEC E6: whether this process runs the Azure DevOps PR polling thread
    # (application/pr_polling_service.py) at all. Whether a cycle actually does anything is
    # ConfiguracaoReview.PollingPrsAtivo (off by default); this only lets a process opt out —
    # the test suites and one-off scripts, which must never poll a real Azure DevOps.
    pr_polling_thread: bool = True

    # Shared-credential HTTP Basic Auth gating the whole app (dashboard + API), see
    # interface/auth.py. Empty auth_password means auth is off — the local single-instance dev
    # flow stays frictionless until a deployment actually sets a real password.
    auth_username: str = "admin"
    auth_password: str = ""

    # PLANO-DIFSEC E3: the .NET parsing sidecar (sidecar/DifSec.Analyzer, `dotnet publish -c
    # Release -o sidecar/bin`). Empty means `<install root>/sidecar/bin/DifSec.Analyzer.dll`.
    difsec_analyzer_path: str = ""

    # Off by default — HTTPSRedirectMiddleware breaks local dev (plain http://localhost) and is
    # only meaningful once this process sits behind a TLS-terminating reverse proxy. Turn on
    # there; see main.py's create_app.
    force_https: bool = False


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    # Deferred import: infrastructure.security.credential_store -> infrastructure.db.models has
    # no import-time dependency on this module, but infrastructure.db.base (a sibling most other
    # infra modules pull in) imports get_settings() at module load time to build its engine —
    # importing credential_store at module scope here would risk a cycle the moment anything it
    # transitively imports grows a db.base dependency. Keeping it local costs nothing since
    # get_settings() is itself @lru_cache'd (this only ever runs once).
    from psycortex.infrastructure.security.credential_store import CREDENTIAL_SETTINGS_FIELDS, load_credential_overlay

    overlay = load_credential_overlay(settings.database_url)
    if overlay:
        updates = {field: overlay[key] for key, field in CREDENTIAL_SETTINGS_FIELDS.items() if key in overlay}
        settings = settings.model_copy(update=updates)
    return settings
