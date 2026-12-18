"""Contract data, backtests and the append-only audit tables.

`ai_calls` and `decisions` are written only through `record_ai_call` and
`record_decision`. `decisions` and `audit_events` are never updated or
deleted; `ai_calls` rows are deleted only by the retention purge
(kemudi_ai/retention.py) and with their project's contract, and keep the
prompt text only when KEMUDI_AI_LOG_PROMPTS is on.
"""

import hashlib
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.types import TypeDecorator
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    sessionmaker,
)

__all__ = [
    "Base",
    "Contract",
    "BaselineVersion",
    "BacktestRun",
    "BacktestResult",
    "CrCheck",
    "AiCall",
    "Decision",
    "AwakJob",
    "AwakEvent",
    "AwakKey",
    "AwakProject",
    "AwakRepo",
    "AwakRole",
    "AwakRunbook",
    "AwakEnvVar",
    "AwakSetupRun",
    "AwakWorkerLease",
    "AwakLlmAlias",
    "AwakLlmUsage",
    "AwakSkill",
    "AwakSkillVersion",
    "AwakSkillSet",
    "AuditEvent",
    "EncryptedText",
    "ai_project",
    "record_event",
    "make_session",
    "init_db",
    "record_ai_call",
    "record_decision",
]


log = logging.getLogger(__name__)


def now() -> datetime:
    return datetime.now(UTC)


# --- encrypted columns -----------------------------------------------------------

ENC_PREFIX = "enc:v1:"


def _field_settings():
    """The settings whose KEMUDI_SECRET_KEY encrypts columns (tests patch this)."""
    from .config import get_settings

    return get_settings()


def _field_fernet():
    """The Fernet for encrypted columns, or None without a usable key."""
    from .awak.crypto import SecretKeyMissing, fernet

    try:
        return fernet(_field_settings())
    except SecretKeyMissing:
        return None


def encrypt_field(value: str) -> str:
    """`enc:v1:<Fernet token>` under KEMUDI_SECRET_KEY. Without a key (a dev
    stack; production refuses to start without one) the value stays as is."""
    if not value or value.startswith(ENC_PREFIX):
        return value
    f = _field_fernet()
    if f is None:
        return value
    return ENC_PREFIX + f.encrypt(value.encode()).decode()


def decrypt_field(value: str | None) -> str | None:
    """The plain value. A token that does not decrypt reads as "" (logged), so
    a changed key never breaks loading the row that holds it."""
    if not value or not value.startswith(ENC_PREFIX):
        return value
    from cryptography.fernet import InvalidToken

    f = _field_fernet()
    if f is not None:
        try:
            return f.decrypt(value.removeprefix(ENC_PREFIX).encode()).decode()
        except InvalidToken:
            pass
    log.error("an encrypted column does not decrypt with KEMUDI_SECRET_KEY; read as empty")
    return ""


class EncryptedText(TypeDecorator):
    """Text encrypted at rest (Fernet, KEMUDI_SECRET_KEY); plain in Python."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return encrypt_field(value) if isinstance(value, str) else value

    def process_result_value(self, value, dialect):
        return decrypt_field(value)


class UtcDateTime(TypeDecorator):
    """A moment, whatever zone it was given in. SQLite keeps no zone: a time
    in WIB written as it is would be read back as UTC, seven hours off."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            return value.astimezone(UTC).replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


# --- which project an AI call is for --------------------------------------------

_ai_call_project: ContextVar[str] = ContextVar("ai_call_project", default="")


@contextmanager
def ai_project(slug: str) -> Iterator[None]:
    """AI calls recorded inside are tagged with `slug`, so deleting the
    project's contract deletes them too."""
    token = _ai_call_project.set(slug)
    try:
        yield
    finally:
        _ai_call_project.reset(token)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class Contract(Base):
    __tablename__ = "contracts"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_slug: Mapped[str] = mapped_column(String(200), unique=True)
    filename: Mapped[str] = mapped_column(String(300))
    sections: Mapped[list[Any]] = mapped_column(default=list)
    lang: Mapped[str] = mapped_column(String(5), default="id")
    rate_card: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=now)
    # Rupiah figures are shown in CR check results only when the project
    # opts in: the estimates are indicative (see the pilot backtest).
    show_prices: Mapped[bool] = mapped_column(default=False)
    # The uploaded file (kept under this hash in the evidence folder, so an
    # addendum can name the document it was checked against).
    sha256: Mapped[str] = mapped_column(String(64), default="")


class BaselineVersion(Base):
    __tablename__ = "baseline_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id"))
    # 0 for the working draft; approved versions are 1, 2, ...
    number: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(10), default="draft")
    items: Mapped[list[Any]] = mapped_column(default=list)
    approved_by: Mapped[str | None] = mapped_column(String(200), default=None)
    approved_at: Mapped[datetime | None] = mapped_column(default=None)


class BacktestRun(Base):
    __tablename__ = "backtest_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id"))
    baseline_version_id: Mapped[int] = mapped_column(
        ForeignKey("baseline_versions.id")
    )
    dataset_name: Mapped[str] = mapped_column(String(300))
    started_at: Mapped[datetime] = mapped_column(default=now)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)


class BacktestResult(Base):
    __tablename__ = "backtest_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("backtest_runs.id"))
    ticket_id: Mapped[str] = mapped_column(String(50))
    source: Mapped[str] = mapped_column(String(20), default="")
    date: Mapped[str] = mapped_column(String(20), default="")
    text: Mapped[str] = mapped_column(Text)
    expected: Mapped[dict[str, Any]] = mapped_column(default=dict)
    predicted: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    status: Mapped[str] = mapped_column(String(10), default="ok")
    verdict: Mapped[str | None] = mapped_column(String(10), default=None)


class CrCheck(Base):
    """One on-demand "check against contract" of a Taiga story or issue.
    The AI suggestion is kept as it was; the PM's verdict sits beside it."""

    __tablename__ = "cr_checks"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_slug: Mapped[str] = mapped_column(String(200), index=True)
    ticket_kind: Mapped[str] = mapped_column(String(10))  # userstory | issue
    ticket_ref: Mapped[int] = mapped_column()
    subject: Mapped[str] = mapped_column(String(500), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    baseline_version_id: Mapped[int] = mapped_column(ForeignKey("baseline_versions.id"))
    baseline_number: Mapped[int] = mapped_column(default=0)
    label: Mapped[str] = mapped_column(String(25))
    reasoning: Mapped[str] = mapped_column(Text, default="")
    clause: Mapped[str] = mapped_column(Text, default="")
    # [{ref, title, clauses}] for the baseline items the reasoning cites
    cited: Mapped[list[Any]] = mapped_column(default=list)
    question: Mapped[str | None] = mapped_column(Text, default=None)
    effort_days: Mapped[dict[str, Any]] = mapped_column(default=dict)
    price_idr: Mapped[int] = mapped_column(default=0)
    model: Mapped[str] = mapped_column(String(100), default="")
    checked_by: Mapped[str] = mapped_column(String(200))
    checked_at: Mapped[datetime] = mapped_column(default=now)
    verdict: Mapped[str | None] = mapped_column(String(10), default=None)  # agree | disagree
    corrected_label: Mapped[str | None] = mapped_column(String(25), default=None)
    verdict_note: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[str | None] = mapped_column(String(200), default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)


class AiCall(Base):
    __tablename__ = "ai_calls"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now)
    purpose: Mapped[str] = mapped_column(String(50))
    model: Mapped[str] = mapped_column(String(100))
    prompt: Mapped[str] = mapped_column(Text)
    response: Mapped[str] = mapped_column(Text, default="")
    prompt_tokens: Mapped[int] = mapped_column(default=0)
    completion_tokens: Mapped[int] = mapped_column(default=0)
    latency_ms: Mapped[int] = mapped_column(default=0)
    cost_idr: Mapped[float] = mapped_column(default=0.0)
    ok: Mapped[bool] = mapped_column(default=True)
    # Awak runs: which level the model connection came from (agent|project|
    # server); '' for other calls. Never the key.
    llm_source: Mapped[str] = mapped_column(String(10), default="")
    # The project the call was for ('' when unknown; `ai_project`).
    project_slug: Mapped[str] = mapped_column(String(200), default="")
    # Always set; prompt/response themselves are '' unless KEMUDI_AI_LOG_PROMPTS.
    prompt_sha256: Mapped[str] = mapped_column(String(64), default="")
    response_sha256: Mapped[str] = mapped_column(String(64), default="")


class Decision(Base):
    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now)
    actor: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(50))
    subject: Mapped[str] = mapped_column(String(200))
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)


class AuditEvent(Base):
    """Append-only audit trail of security-relevant changes (kemudi_ai/audit.py).
    `project_slug` is '' for instance-level events (the skill library). The
    detail never holds a secret value."""

    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(default=now, index=True)
    actor_id: Mapped[int | None] = mapped_column(default=None)
    actor_username: Mapped[str] = mapped_column(String(200), default="")
    project_slug: Mapped[str] = mapped_column(String(200), default="", index=True)
    action: Mapped[str] = mapped_column(String(50))
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)


class AwakJob(Base):
    """One story's run through the Awak loop. Mutable: phase and counters."""

    __tablename__ = "awak_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_slug: Mapped[str] = mapped_column(String(200))
    story_id: Mapped[int] = mapped_column()
    story_ref: Mapped[int] = mapped_column()
    branch: Mapped[str] = mapped_column(String(100))
    # queued, running, passed, failed (gave up), stopped (human took over)
    state: Mapped[str] = mapped_column(String(20), default="queued")
    phase: Mapped[str] = mapped_column(String(20), default="")
    attempts: Mapped[int] = mapped_column(default=0)
    infra_errors: Mapped[int] = mapped_column(default=0)
    feedback: Mapped[str] = mapped_column(Text, default="")
    # Where `feedback` came from: human (a person sent the card back), qa
    # (browser QA failed), checks (gates or review), service (the app did not
    # start); '' on rows from before the column, read as human.
    feedback_kind: Mapped[str] = mapped_column(String(10), default="")
    last_sha: Mapped[str] = mapped_column(String(64), default="")
    cost_idr: Mapped[float] = mapped_column(default=0.0)
    started_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)
    # Iteration 2: pinned at pick, kept for rework.
    repo_id: Mapped[int | None] = mapped_column(default=None)
    role_id: Mapped[int | None] = mapped_column(default=None)
    # The repo as the last attempt ran it; a merge refuses if it changed since.
    repo_url: Mapped[str] = mapped_column(String(500), default="")
    repo_branch: Mapped[str] = mapped_column(String(100), default="")
    prompt_version: Mapped[str] = mapped_column(String(80), default="")
    merge_mode: Mapped[str] = mapped_column(String(10), default="")  # snapshot at pick
    # '' | requested | merging | merged | failed
    merge_state: Mapped[str] = mapped_column(String(12), default="")
    merged_sha: Mapped[str] = mapped_column(String(64), default="")
    merge_error: Mapped[str] = mapped_column(Text, default="")


class AwakKey(Base):
    """A Kemudi-generated SSH key pair. The private half is a Fernet token."""

    __tablename__ = "awak_keys"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_kind: Mapped[str] = mapped_column(String(10))  # repo | machine
    owner_id: Mapped[int] = mapped_column()
    public_key: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(100))
    private_key_enc: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(default=now)


class AwakProject(Base):
    """Per-project Awak settings (Project settings -> Agent)."""

    __tablename__ = "awak_projects"
    slug: Mapped[str] = mapped_column(String(200), primary_key=True)
    enabled: Mapped[bool] = mapped_column(default=False)
    merge_mode: Mapped[str] = mapped_column(String(10), default="approve")
    # off | gates | browser: what runs after the commit is collected. Added to
    # an old table without a default: NULL marks a row the one-time fix-up
    # (`_set_qa_modes`) has not reached yet.
    qa_mode: Mapped[str] = mapped_column(String(10), default="gates",
                                         info={"migrate_default": False})
    # Encrypted at rest (it may hold a token); plain in Python.
    deploy_command: Mapped[str] = mapped_column(EncryptedText, default="")
    executor: Mapped[str] = mapped_column(String(10), default="local")
    ssh_host: Mapped[str] = mapped_column(String(255), default="")
    ssh_port: Mapped[int] = mapped_column(default=22)
    ssh_user: Mapped[str] = mapped_column(String(64), default="")
    ssh_key_id: Mapped[int | None] = mapped_column(ForeignKey("awak_keys.id"), default=None)
    preflight: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # BYOK, project level ("all agents"). The key is a Fernet token; set means
    # base_url and model are both non-empty.
    llm_base_url: Mapped[str] = mapped_column(String(500), default="")
    llm_model: Mapped[str] = mapped_column(String(100), default="")
    llm_api_key_enc: Mapped[str] = mapped_column(Text, default="")
    llm_key_last4: Mapped[str] = mapped_column(String(4), default="")
    # True when llm_base_url is plain http to a public address, saved with an
    # admin's explicit acknowledgement; NULL on rows from before the column.
    llm_insecure_http: Mapped[bool | None] = mapped_column(default=None)
    # The worker's last failure for this project (e.g. the bot cannot open it);
    # cleared on the next pass that reaches the board.
    last_error: Mapped[str] = mapped_column(Text, default="")
    last_error_at: Mapped[datetime | None] = mapped_column(default=None)
    # Usage limits (kemudi_ai/awak/usage.py). NULL or 0 = unlimited. The
    # monthly budget counts every proxied model token of the project in the
    # calendar month (UTC); the story cap counts one story's run (job).
    token_budget_monthly: Mapped[int | None] = mapped_column(default=None)
    token_cap_story: Mapped[int | None] = mapped_column(default=None)
    # Price override for this project's model calls, per 1M tokens, in
    # `price_currency` (USD | IDR). NULL = the price table (KEMUDI_LLM_PRICES).
    price_input_per_1m: Mapped[float | None] = mapped_column(default=None)
    price_cached_input_per_1m: Mapped[float | None] = mapped_column(default=None)
    price_output_per_1m: Mapped[float | None] = mapped_column(default=None)
    price_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    updated_by: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(default=now)


class AwakRepo(Base):
    __tablename__ = "awak_repos"
    __table_args__ = (UniqueConstraint("project_slug", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_slug: Mapped[str] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(10), default="web")  # web|api|mobile|other
    url: Mapped[str] = mapped_column(String(500))
    default_branch: Mapped[str] = mapped_column(String(100), default="main")
    subdir: Mapped[str] = mapped_column(String(200), default="")
    # Newline-separated command lines.
    install_cmd: Mapped[str] = mapped_column(Text, default="")
    check_cmd: Mapped[str] = mapped_column(Text, default="")
    build_cmd: Mapped[str] = mapped_column(Text, default="")
    run_cmd: Mapped[str] = mapped_column(Text, default="")
    key_id: Mapped[int | None] = mapped_column(ForeignKey("awak_keys.id"), default=None)
    last_check: Mapped[dict[str, Any]] = mapped_column(default=dict)
    position: Mapped[int] = mapped_column(default=0)
    updated_by: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(default=now)


class AwakRole(Base):
    __tablename__ = "awak_roles"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_slug: Mapped[str] = mapped_column(String(200))
    template: Mapped[str] = mapped_column(String(20))  # frontend|backend|qa
    name: Mapped[str] = mapped_column(String(100))
    area: Mapped[str] = mapped_column(String(20))  # web|backend|qa
    model: Mapped[str] = mapped_column(String(100))
    repo_ids: Mapped[list[Any]] = mapped_column(default=list)
    allowed_paths: Mapped[list[Any]] = mapped_column(default=list)
    denied_paths: Mapped[list[Any]] = mapped_column(default=list)
    prompt_overlay: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(default=True)
    version: Mapped[int] = mapped_column(default=1)
    # Skill slugs (awak_skills) this role's runs get, in order. NULL on rows
    # from before the column: read as [].
    skills: Mapped[list[Any]] = mapped_column(default=list)
    # BYOK, agent level; same shape as AwakProject's.
    llm_base_url: Mapped[str] = mapped_column(String(500), default="")
    llm_model: Mapped[str] = mapped_column(String(100), default="")
    llm_api_key_enc: Mapped[str] = mapped_column(Text, default="")
    llm_key_last4: Mapped[str] = mapped_column(String(4), default="")
    # True when llm_base_url is plain http to a public address, saved with an
    # admin's explicit acknowledgement; NULL on rows from before the column.
    llm_insecure_http: Mapped[bool | None] = mapped_column(default=None)
    updated_by: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(default=now)


class AwakRunbook(Base):
    """A project's runbook (kemudi_ai/awak/runbook.py), as an admin approved it."""

    __tablename__ = "awak_runbooks"
    project_slug: Mapped[str] = mapped_column(String(200), primary_key=True)
    spec: Mapped[dict[str, Any]] = mapped_column(default=dict)
    version: Mapped[int] = mapped_column(default=0)
    approved_by: Mapped[str] = mapped_column(String(200), default="")
    approved_at: Mapped[datetime | None] = mapped_column(default=None)
    updated_by: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(default=now)


class AwakEnvVar(Base):
    """A project's env value (kemudi_ai/awak/vault.py). The value is a Fernet
    token under a key derived for the vault, secret or not; a secret's value
    is never returned by the API."""

    __tablename__ = "awak_env_vars"
    __table_args__ = (UniqueConstraint("project_slug", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_slug: Mapped[str] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(String(64))
    value_enc: Mapped[str] = mapped_column(Text)
    secret: Mapped[bool] = mapped_column(default=True)
    updated_by: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(default=now)


class AwakSetupRun(Base):
    """A Setup Assistant run (kemudi_ai/awak/setup.py): the agent proposes a
    runbook, the runner proves it, an admin approves it. Every text in it
    (steps, error, feedback) is redacted before it is stored."""

    __tablename__ = "awak_setup_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_slug: Mapped[str] = mapped_column(String(200), index=True)
    # queued, reading, proving, needs_input, ready, approved, failed, cancelled,
    # superseded (a ready run a newer run or approval replaced)
    state: Mapped[str] = mapped_column(String(20), default="queued")
    round: Mapped[int] = mapped_column(default=1)
    # {draft, runbook, env_help, feedback, turns, infra_errors, report}
    proposal: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # [{name, ok, output, red?}], output a redacted tail of at most 4 KB
    steps: Mapped[list[Any]] = mapped_column(default=list)
    # [{name, description, secret}]
    missing_env: Mapped[list[Any]] = mapped_column(default=list)
    # Saved vault values the proposal wires and an admin has not confirmed
    # yet: [{name, secret, used_in: ["services.api.env", "init[0]", ...]}]
    confirm_env: Mapped[list[Any]] = mapped_column(default=list)
    # Vault names an admin confirmed for this run's proof (or typed in it)
    confirmed_env: Mapped[list[Any]] = mapped_column(default=list)
    # After an environment problem: not stepped again before this time
    not_before: Mapped[datetime | None] = mapped_column(default=None, nullable=True)
    # relative to <workspace>/<slug>/setup/ ("<repo>/.qa/setup/home.png")
    screenshot: Mapped[str] = mapped_column(String(500), default="")
    resources: Mapped[dict[str, Any]] = mapped_column(default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    cost_idr: Mapped[float] = mapped_column(default=0.0)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)


class AwakLlmAlias(Base):
    """A per-run model name Awak sends to the orchestrator's model proxy. It
    maps to a project/role, not to a key; rows are deleted when the run ends.
    Naive UTC times."""

    __tablename__ = "awak_llm_aliases"
    alias: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_slug: Mapped[str] = mapped_column(String(200))
    role_id: Mapped[int | None] = mapped_column(default=None)
    # The model for the server-default level (the role's model, or QA's).
    fallback_model: Mapped[str] = mapped_column(String(100), default="")
    purpose: Mapped[str] = mapped_column(String(50), default="")
    expires_at: Mapped[datetime] = mapped_column()
    # What the proxy saw upstream during the run: a run whose every model call
    # failed is the provider's fault, not the story's (an infra error).
    upstream_ok: Mapped[int] = mapped_column(default=0)
    upstream_errors: Mapped[int] = mapped_column(default=0)
    upstream_error: Mapped[str] = mapped_column(Text, default="")
    # The Hermes profile (sk-<setid>) the run goes through: the skill-set
    # sweep never removes a set a live alias names.
    profile: Mapped[str] = mapped_column(String(40), default="")
    # What the run is for: a story's job or a Setup Assistant run (usage
    # accounting and the per-story token cap).
    job_id: Mapped[int | None] = mapped_column(default=None)
    setup_run_id: Mapped[int | None] = mapped_column(default=None)
    # The data class of a pod card (awak/routes.py) and whether the client
    # allows AI to read its data. NULL: a project without the pod workflow,
    # where the proxy does not ask.
    data_class: Mapped[str | None] = mapped_column(String(40), default=None)
    data_permission: Mapped[bool | None] = mapped_column(default=None)
    # Set when the proxy refused a call because of that class.
    route_stop: Mapped[str] = mapped_column(Text, default="")
    # Set when the proxy refused a call over the project's token budget.
    budget_stop: Mapped[str] = mapped_column(Text, default="")


class PortfolioPref(Base):
    """A superadmin's portfolio filter: the project slugs left out of the
    helicopter view. Stored as exclusions so a new project shows by default."""

    __tablename__ = "portfolio_prefs"
    user_id: Mapped[int] = mapped_column(primary_key=True)
    excluded: Mapped[list[Any]] = mapped_column(default=list)
    updated_at: Mapped[datetime] = mapped_column(default=now)


class AwakLlmUsage(Base):
    """One proxied model call: the tokens the provider reported and what they
    cost (kemudi_ai/awak/usage.py). `cost_idr` NULL = the price is unknown
    (no price for the model), never a silent 0. Naive UTC times."""

    __tablename__ = "awak_llm_usage"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(index=True)
    project_slug: Mapped[str] = mapped_column(String(200), index=True)
    # The run's alias (the alias row itself is deleted when the run ends).
    alias: Mapped[str] = mapped_column(String(64), default="", index=True)
    purpose: Mapped[str] = mapped_column(String(50), default="")
    job_id: Mapped[int | None] = mapped_column(default=None, index=True)
    setup_run_id: Mapped[int | None] = mapped_column(default=None)
    model: Mapped[str] = mapped_column(String(100), default="")
    llm_source: Mapped[str] = mapped_column(String(10), default="")
    prompt_tokens: Mapped[int] = mapped_column(default=0)
    cached_tokens: Mapped[int] = mapped_column(default=0)
    completion_tokens: Mapped[int] = mapped_column(default=0)
    # False when the provider's answer carried no usage (tokens unknown).
    usage_reported: Mapped[bool] = mapped_column(default=True)
    cost_idr: Mapped[float | None] = mapped_column(default=None)
    # Where the price came from: project | table | flat | '' (unknown).
    price_source: Mapped[str] = mapped_column(String(10), default="")


class AwakSkill(Base):
    """A skill in the Kemudi library (kemudi_ai/awak/skills.py). The files
    live in its versions; `current_version` is the one runs get."""

    __tablename__ = "awak_skills"
    slug: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str] = mapped_column(String(20))  # builtin|local|marketplace
    title: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    license: Mapped[str] = mapped_column(String(100), default="")
    enabled: Mapped[bool] = mapped_column(default=True)
    current_version: Mapped[int] = mapped_column(default=0)
    # The highest version number ever given (skills.next_version): a deleted
    # pending version's number is never reused, so an approve can never
    # apply content other than the one reviewed under that number.
    last_version: Mapped[int] = mapped_column(default=0)
    # Where it came from: {repo, commit, path, ...} or {uploaded_by}.
    origin: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)


class AwakSkillVersion(Base):
    """Immutable files of one skill version: {path: base64}, at most 2 MB."""

    __tablename__ = "awak_skill_versions"
    __table_args__ = (UniqueConstraint("slug", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column()
    sha256: Mapped[str] = mapped_column(String(64))  # skills.canonical_sha
    files: Mapped[dict[str, Any]] = mapped_column(default=dict)
    size: Mapped[int] = mapped_column(default=0)
    # {"findings": [{rule, severity, path, line, excerpt}], "warnings": [...]}
    scan: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|pending
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(default=now)
    # A marketplace version's source: {repo, sha, path, license}; NULL in rows
    # from before the column.
    origin: Mapped[dict[str, Any] | None] = mapped_column(default=dict)


class AwakSkillMarketplace(Base):
    """A registered skill marketplace: a GitHub repo with
    .claude-plugin/marketplace.json (or a skills/ folder). kemudi_ai/awak/marketplace.py.
    `listing` caches the last refresh (plugins -> skills, at `last_sha`)."""

    __tablename__ = "awak_skill_marketplaces"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    owner: Mapped[str] = mapped_column(String(100))
    repo: Mapped[str] = mapped_column(String(100))
    ref: Mapped[str] = mapped_column(String(200), default="")  # "" = default branch
    builtin: Mapped[bool] = mapped_column(default=False)
    last_sha: Mapped[str] = mapped_column(String(40), default="")
    last_fetched_at: Mapped[datetime | None] = mapped_column(default=None)
    error: Mapped[str] = mapped_column(Text, default="")
    listing: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(default=now)


class AwakSkillSet(Base):
    """A materialised skill set (/opt/skills/sets/<setid>, profile sk-<setid>),
    for the sweep: when a run last used it. Naive UTC times."""

    __tablename__ = "awak_skill_sets"
    setid: Mapped[str] = mapped_column(String(32), primary_key=True)
    # [{slug, version, sha256, source}]
    skills: Mapped[list[Any]] = mapped_column(default=list)
    created_at: Mapped[datetime] = mapped_column()
    last_used_at: Mapped[datetime] = mapped_column()


class AwakWorkerLease(Base):
    """One row: the Awak worker allowed to run. Claimed with a conditional
    UPDATE (or the first INSERT); naive UTC times."""

    __tablename__ = "awak_worker_lease"
    id: Mapped[int] = mapped_column(primary_key=True)  # always 1
    holder: Mapped[str] = mapped_column(String(200))
    expires_at: Mapped[datetime] = mapped_column()


class ProductRun(Base):
    """One run of a product agent (kemudi_ai/product/): research or a report
    that ends in a Markdown document. Times are aware UTC."""

    __tablename__ = "product_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_slug: Mapped[str] = mapped_column(String(200), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # competitor|features|report|custom
    title: Mapped[str] = mapped_column(String(200), default="")
    brief: Mapped[str] = mapped_column(Text, default="")
    lang: Mapped[str] = mapped_column(String(5), default="id")
    options: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # queued, running, done, failed
    status: Mapped[str] = mapped_column(String(10), default="queued")
    # While running: context | research | data | writing.
    stage: Mapped[str] = mapped_column(String(20), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    # Whether the open web was read for it (kemudi-riset).
    web: Mapped[bool] = mapped_column(default=False)
    report: Mapped[str] = mapped_column(Text, default="")
    suggestions: Mapped[list[Any]] = mapped_column(default=list)
    sources: Mapped[list[Any]] = mapped_column(default=list)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_by_id: Mapped[int | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=now)
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)


class AwakNote(Base):
    """A hint a coding run left about a repo for the next run there
    (awak/notes.py). Model-written: data, never instructions."""

    __tablename__ = "awak_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now)
    project_slug: Mapped[str] = mapped_column(String(200), index=True)
    repo_id: Mapped[int | None] = mapped_column(default=None)
    job_id: Mapped[int | None] = mapped_column(default=None)
    text: Mapped[str] = mapped_column(String(300))


# --- the pod workflow (kemudi_ai/pods) -------------------------------------------
# Cards, columns, pods and limits are kemudi-back's (kemudi_flow). Rows here
# are keyed by Taiga's project and story ids: a deleted project's slug can be
# given out again, its id cannot.


class PodCluster(Base):
    """A cluster's calendar and agreed limits (pods/settings.py)."""

    __tablename__ = "pod_clusters"
    cluster_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    # {"tz", "start", "end", "holidays": {iso date: name}}; {} = the defaults
    calendar: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # {"intake", "shaping", "ready": working days; "review_hours", "blocked_hours"}
    limits: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # What the scorecard is about, e.g. the pilot: {"start", "end"} (ISO dates)
    period: Mapped[dict[str, Any]] = mapped_column(default=dict)
    updated_by: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=now)


class PodProject(Base):
    """What a pod project's contract side needs besides the contract itself."""

    __tablename__ = "pod_projects"
    project_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    slug: Mapped[str] = mapped_column(String(200), index=True)
    # The client's written permission to let a model read its documents:
    # {"allowed", "signer", "date", "evidence", "by", "at"}; {} = not asked.
    ai_permission: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # Who may sign for the client: [{"name", "position", "email", "may": [...]}]
    signatories: Mapped[list[Any]] = mapped_column(default=list)
    # {"type": lumpsum|man_month|mixed, "buyer": government|bumn|private, "value_idr"}
    terms: Mapped[dict[str, Any]] = mapped_column(default=dict)
    updated_by: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=now)


class PodGate(Base):
    """One decision at a gate. Append-only: a correction is a new row."""

    __tablename__ = "pod_gates"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(index=True)
    project_slug: Mapped[str] = mapped_column(String(200))
    story_id: Mapped[int] = mapped_column(index=True)
    story_ref: Mapped[int] = mapped_column()
    gate: Mapped[str] = mapped_column(String(5))  # g0 | g1 | g2 | g3
    # g0: pass postpone reject reshape split stop; g1, g2: pass return;
    # g3: reached partly missed
    outcome: Mapped[str] = mapped_column(String(12))
    decided_at: Mapped[datetime] = mapped_column(UtcDateTime)
    recorded_at: Mapped[datetime] = mapped_column(UtcDateTime, default=now)
    recorded_by_id: Mapped[int | None] = mapped_column(default=None)
    recorded_by: Mapped[str] = mapped_column(String(200), default="")
    # Whose decision it is when somebody else typed it in.
    on_behalf: Mapped[str] = mapped_column(String(200), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    # Requirements that were open when it passed: [{"key", "reason"}]
    open_items: Mapped[list[Any]] = mapped_column(default=list)
    # The bet as it was decided (appetite, class, tier, label...), and for G3
    # the result.
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)


class PodCheck(Base):
    """One ticked line of a gate's checklist, with its evidence."""

    __tablename__ = "pod_checks"
    __table_args__ = (UniqueConstraint("story_id", "gate", "item"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(index=True)
    story_id: Mapped[int] = mapped_column(index=True)
    gate: Mapped[str] = mapped_column(String(5))
    item: Mapped[str] = mapped_column(String(30))
    done: Mapped[bool] = mapped_column(default=True)
    # By the Tech Anchor, or by a stand-in the Delivery Manager named.
    anchor: Mapped[bool] = mapped_column(default=False)
    evidence: Mapped[str] = mapped_column(Text, default="")
    by_id: Mapped[int | None] = mapped_column(default=None)
    by: Mapped[str] = mapped_column(String(200), default="")
    at: Mapped[datetime] = mapped_column(UtcDateTime, default=now)


class PodAsk(Base):
    """A question to the client, from asking to the written answer. It stops
    the appetite clock, feeds the client's latency and is the evidence of a
    sign-off. The answer is filled in once; a correction is a new row."""

    __tablename__ = "pod_asks"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(index=True)
    project_slug: Mapped[str] = mapped_column(String(200))
    story_id: Mapped[int] = mapped_column(index=True)
    story_ref: Mapped[int] = mapped_column()
    # clarification | g1 | uat | cr_offer | cr_interim | addendum | bast
    kind: Mapped[str] = mapped_column(String(15))
    question: Mapped[str] = mapped_column(Text, default="")
    # What was put in front of the client: [{"label", "url"}]
    package: Mapped[list[Any]] = mapped_column(default=list)
    change_id: Mapped[int | None] = mapped_column(default=None)
    asked_at: Mapped[datetime] = mapped_column(UtcDateTime)
    asked_by: Mapped[str] = mapped_column(String(200), default="")
    recipient: Mapped[str] = mapped_column(String(200), default="")
    channel: Mapped[str] = mapped_column(String(20), default="")
    sla_days: Mapped[int] = mapped_column(default=3)
    reminded_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    escalated_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    # approved | approved_with_notes | rejected | postponed | withdrawn
    answer: Mapped[str | None] = mapped_column(String(20), default=None)
    answered_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    signer: Mapped[str] = mapped_column(String(200), default="")
    position: Mapped[str] = mapped_column(String(200), default="")
    # email | signed_document | e_signature | minutes | letter | whatsapp
    method: Mapped[str] = mapped_column(String(20), default="")
    # [{"name", "url", "attachment": id, "sha256"}]
    evidence: Mapped[list[Any]] = mapped_column(default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    # UAT: {"passed", "failed", "undecided"}
    counts: Mapped[dict[str, Any]] = mapped_column(default=dict)
    recorded_by: Mapped[str] = mapped_column(String(200), default="")
    recorded_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)


class PodLabel(Base):
    """A person's contract label on a card, with the contract's own clause.
    Append-only: the newest row is the label. The AI check only suggests."""

    __tablename__ = "pod_labels"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(index=True)
    project_slug: Mapped[str] = mapped_column(String(200))
    story_id: Mapped[int] = mapped_column(index=True)
    story_ref: Mapped[int] = mapped_column()
    # in_baseline | cr_candidate | needs_clarification | no_contract
    label: Mapped[str] = mapped_column(String(25))
    clause: Mapped[str] = mapped_column(String(300), default="")
    reason: Mapped[str] = mapped_column(Text, default="")  # internal
    client_reason: Mapped[str] = mapped_column(Text, default="")  # may go in the annex
    check_id: Mapped[int | None] = mapped_column(default=None)
    by_id: Mapped[int | None] = mapped_column(default=None)
    by: Mapped[str] = mapped_column(String(200), default="")
    role: Mapped[str] = mapped_column(String(30), default="")
    at: Mapped[datetime] = mapped_column(UtcDateTime, default=now)


class PodRequest(Base):
    """A client's request as it came in. The quote never changes: it is what
    an addendum will cite."""

    __tablename__ = "pod_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(index=True)
    project_slug: Mapped[str] = mapped_column(String(200))
    story_id: Mapped[int] = mapped_column(unique=True)
    story_ref: Mapped[int] = mapped_column()
    quote: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(20), default="")
    received_on: Mapped[str] = mapped_column(String(10), default="")  # ISO date
    requested_by: Mapped[str] = mapped_column(String(200), default="")
    position: Mapped[str] = mapped_column(String(200), default="")
    # The bet it came up in: after that bet's sign-off it is new scope.
    related_ref: Mapped[int | None] = mapped_column(default=None)
    evidence: Mapped[list[Any]] = mapped_column(default=list)
    by: Mapped[str] = mapped_column(String(200), default="")
    at: Mapped[datetime] = mapped_column(UtcDateTime, default=now)


class PodProgress(Base):
    """How many acceptance tests pass, as PD Technical counted them."""

    __tablename__ = "pod_progress"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(index=True)
    story_id: Mapped[int] = mapped_column(index=True)
    passed: Mapped[int] = mapped_column(default=0)
    total: Mapped[int] = mapped_column(default=0)
    by: Mapped[str] = mapped_column(String(200), default="")
    at: Mapped[datetime] = mapped_column(UtcDateTime, default=now)


class PodChange(Base):
    """A change request (CR) from the label to the signed addendum
    (pods/changes.py). Money in it is never shown without the right to see it."""

    __tablename__ = "pod_changes"
    __table_args__ = (UniqueConstraint("project_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(index=True)
    project_slug: Mapped[str] = mapped_column(String(200))
    story_id: Mapped[int] = mapped_column(index=True)
    story_ref: Mapped[int] = mapped_column()
    number: Mapped[int] = mapped_column()
    title: Mapped[str] = mapped_column(String(500), default="")
    # recorded, estimating, deciding, offered, drafting, signing, signed,
    # postponed, rejected, free, withdrawn
    state: Mapped[str] = mapped_column(String(12), default="recorded")
    state_since: Mapped[datetime] = mapped_column(UtcDateTime, default=now)
    # The estimate being worked on; an offered one is copied to `versions`.
    estimate: Mapped[dict[str, Any]] = mapped_column(default=dict)
    versions: Mapped[list[Any]] = mapped_column(default=list)
    schedule_effect: Mapped[str] = mapped_column(Text, default="")
    scope_in: Mapped[str] = mapped_column(Text, default="")
    scope_out: Mapped[str] = mapped_column(Text, default="")
    # {"position": agree|object|silent, "note", "by", "at"}
    am_position: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # [{"outcome", "reason", "by", "at", "version"}]
    decisions: Mapped[list[Any]] = mapped_column(default=list)
    # {"number", "date", "evidence"}
    addendum: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=now)


class PodTarget(Base):
    """A scorecard metric's baseline and target. Append-only: the newest row
    counts, and a changed one says why."""

    __tablename__ = "pod_targets"
    id: Mapped[int] = mapped_column(primary_key=True)
    cluster_id: Mapped[int] = mapped_column(index=True)
    metric: Mapped[str] = mapped_column(String(30))
    baseline: Mapped[float | None] = mapped_column(default=None)
    target: Mapped[float | None] = mapped_column(default=None)
    note: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(200), default="")
    at: Mapped[datetime] = mapped_column(UtcDateTime, default=now)


class PodTyped(Base):
    """A number only a person has: the pulse average, modules with one
    contributor, requests found outside Kemudi, pods that want to go on."""

    __tablename__ = "pod_typed"
    id: Mapped[int] = mapped_column(primary_key=True)
    cluster_id: Mapped[int] = mapped_column(index=True)
    metric: Mapped[str] = mapped_column(String(30))
    on: Mapped[str] = mapped_column(String(10))  # ISO date it is about
    value: Mapped[float] = mapped_column()
    of: Mapped[float | None] = mapped_column(default=None)
    note: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(200), default="")
    at: Mapped[datetime] = mapped_column(UtcDateTime, default=now)


class PodSnapshot(Base):
    """The scorecard as it was for a review. Never changed afterwards."""

    __tablename__ = "pod_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    cluster_id: Mapped[int] = mapped_column(index=True)
    label: Mapped[str] = mapped_column(String(200), default="")
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    by: Mapped[str] = mapped_column(String(200), default="")
    at: Mapped[datetime] = mapped_column(UtcDateTime, default=now)


class AwakEvent(Base):
    """Append-only log of job steps."""

    __tablename__ = "awak_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now)
    job_id: Mapped[int] = mapped_column(ForeignKey("awak_jobs.id"))
    kind: Mapped[str] = mapped_column(String(30))
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)


def record_event(session: Session, job_id: int, kind: str, detail: dict) -> AwakEvent:
    row = AwakEvent(job_id=job_id, kind=kind, detail=detail)
    session.add(row)
    session.commit()
    return row


def make_session(db_url: str) -> sessionmaker[Session]:
    if db_url.startswith("sqlite:///") and not db_url.startswith("sqlite:///:"):
        Path(db_url.removeprefix("sqlite:///")).parent.mkdir(
            parents=True, exist_ok=True
        )
    kwargs: dict[str, Any] = {}
    if db_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    if ":memory:" in db_url:
        kwargs["poolclass"] = StaticPool  # one shared in-memory database
    engine = create_engine(db_url, **kwargs)
    init_db(engine)
    return sessionmaker(engine, expire_on_commit=False)


def init_db(engine, host_git: str | None = None) -> None:
    """`host_git`: the local Kemudi repo (settings.host_git), for one-time
    data fix-ups; read from the settings when not given."""
    Base.metadata.create_all(engine)
    _migrate(engine)
    _setup_run_index(engine)
    _set_qa_modes(engine, host_git)
    _encrypt_deploy_commands(engine)


def _encrypt_deploy_commands(engine) -> int:
    """Encrypts deploy commands stored in plain text (rows from before the
    column was encrypted). Needs KEMUDI_SECRET_KEY; without one they stay as
    they are and are encrypted on a later start that has it."""
    if _field_fernet() is None:
        return 0
    n = 0
    with engine.begin() as conn:
        rows = conn.execute(text(
            "SELECT slug, deploy_command FROM awak_projects "
            "WHERE deploy_command IS NOT NULL AND deploy_command != ''")).all()
        for slug, value in rows:
            if value.startswith(ENC_PREFIX):
                continue
            conn.execute(text("UPDATE awak_projects SET deploy_command = :v WHERE slug = :s"),
                         {"v": encrypt_field(value), "s": slug})
            n += 1
    if n:
        log.info("encrypted %d stored deploy command(s)", n)
    return n


# The setup run states that hold a project (kemudi_ai/awak/setup.py ACTIVE).
SETUP_ACTIVE = ("queued", "reading", "proving", "needs_input")


def _setup_run_index(engine) -> None:
    """At most one active setup run per project, enforced by the database (a
    partial unique index, SQLite and PostgreSQL), so two starts at once cannot
    both insert. Rows from before it that break the rule leave the index out
    (logged); the API's check still holds them."""
    states = ", ".join(_sql_literal(s) for s in SETUP_ACTIVE)
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_awak_setup_runs_active "
                f"ON awak_setup_runs (project_slug) WHERE state IN ({states})"))
    except Exception as e:  # noqa: BLE001 - the service must still start
        import logging

        logging.getLogger(__name__).warning(
            "awak_setup_runs: the one-active-run index was not created: %s", e)


def _set_qa_modes(engine, host_git: str | None) -> None:
    """For projects from before `awak_projects.qa_mode` (NULL there): those
    with the Kemudi repo keep browser QA (iteration 1-2 behaviour); the others
    get `gates`, and `auto` merge, which needs browser QA, becomes `approve`.
    Driven by the NULLs, in one transaction, so a crash in between is
    finished on the next start and a fixed-up row is never touched again."""
    with Session(engine) as db:
        rows = db.query(AwakProject).filter(AwakProject.qa_mode.is_(None)).all()
        if not rows:
            return
        if host_git is None:
            from .config import get_settings

            host_git = get_settings().host_git
        kemudi = {r.project_slug for r in db.query(AwakRepo).filter_by(url=host_git)}
        for p in rows:
            p.qa_mode = "browser" if p.slug in kemudi else "gates"
            if p.merge_mode == "auto" and p.qa_mode != "browser":
                p.merge_mode = "approve"
                db.add(Decision(actor="migration", action="awak_settings", subject=p.slug,
                                detail={"changed": {"merge_mode": "approve"},
                                        "reason": "auto merge needs QA mode browser"}))
        db.commit()


# Tables that existed before a column was added to them. `create_all` never
# alters an existing table, so missing columns are added here.
_MIGRATED_TABLES = ("contracts", "awak_jobs", "awak_projects", "awak_roles", "ai_calls",
                    "awak_llm_aliases", "awak_setup_runs", "awak_skill_versions",
                    "awak_skills",
                    "pod_clusters", "pod_projects", "pod_gates", "pod_checks", "pod_asks",
                    "pod_labels", "pod_requests", "pod_progress", "pod_changes", "pod_targets",
                    "pod_typed", "pod_snapshots")


def _sql_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _migrate(engine) -> dict[str, set[str]]:
    """Adds missing columns; returns {table: names of the columns added}."""
    added: dict[str, set[str]] = {}
    for name in _MIGRATED_TABLES:
        table = Base.metadata.tables[name]
        existing = {c["name"] for c in inspect(engine).get_columns(name)}
        missing = [c for c in table.columns if c.name not in existing]
        if not missing:
            continue
        added[name] = {c.name for c in missing}
        with engine.begin() as conn:
            for col in missing:
                ddl = f"ALTER TABLE {name} ADD COLUMN {col.name} {col.type.compile(dialect=engine.dialect)}"
                default = col.default.arg if col.default is not None else None
                if col.info.get("migrate_default") is False:
                    default = None  # left NULL for a data fix-up to fill in
                if default is not None and not callable(default):
                    ddl += f" DEFAULT {_sql_literal(default)}"
                    if not col.nullable:
                        ddl += " NOT NULL"
                conn.execute(text(ddl))
    return added


def sha256_text(value: str) -> str:
    return hashlib.sha256((value or "").encode()).hexdigest()


def record_ai_call(session: Session, *, log_prompts: bool | None = None,
                   **fields: Any) -> AiCall:
    """Hashes of the prompt and response always; the texts only when
    `log_prompts` (default: KEMUDI_AI_LOG_PROMPTS) is on. The project comes
    from `ai_project` unless given."""
    if log_prompts is None:
        log_prompts = _field_settings().ai_log_prompts
    if not fields.get("project_slug"):
        fields["project_slug"] = _ai_call_project.get()
    prompt, response = fields.get("prompt") or "", fields.get("response") or ""
    fields["prompt_sha256"] = sha256_text(prompt)
    fields["response_sha256"] = sha256_text(response)
    if not log_prompts:
        fields["prompt"], fields["response"] = "", ""
    row = AiCall(**fields)
    session.add(row)
    session.commit()
    return row


def record_decision(
    session: Session, actor: str, action: str, subject: str, detail: dict
) -> Decision:
    """Decisions the audit trail covers are mirrored to `audit_events`."""
    row = Decision(actor=actor, action=action, subject=subject, detail=detail)
    session.add(row)
    session.commit()
    from .audit import mirror_decision

    mirror_decision(session, row)
    return row
