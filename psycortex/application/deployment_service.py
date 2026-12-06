"""Módulo de Implantação: applies (or reverts) one Committee-approved demand's change to a
project's real environment, following Project.deployment_profile exactly. The Committee/pipeline
never choose *what* runs — only a human, once, in the settings panel (see
infrastructure/deploy/profile_redaction.py for why the profile is never echoed back with real
credentials). This module only decides *whether* a deploy is allowed to start
(`can_deploy` — a reprovada demand never deploys; a latest Committee verdict that is not an
approval needs a named human's confirmation and reason, recorded on the run) and drives the fixed
step sequence declared in infrastructure/deploy/*.py, committing the growing step log after every
single step (same per-step-commit visibility ADR-0001 already established for pipeline stages),
so a deploy in progress is visible, and a failure never silently continues past the point it
happened.

ADR-0034/ADR-0035: `Project.deployment_profile["targets"]` is a *list* of independently named,
typed targets (type "iis" | "windows_service" | "database"), not one fixed slot per type — the
real environment this runs against has 18 IIS applications and ~28 Windows services behind one
project, and a given demand almost never touches all of them. A deploy run always declares an
explicit subset of *target names* to execute (see start_deployment) — the plan only ever contains
steps for that subset, and each step name carries its target (`"copy_files:KYC"`), so multiple
targets of the same type can appear in one run without colliding.

Step order — backups for every selected target always happen before anything destructive across
the WHOLE run, which is what makes `revert_deployment` safe to offer regardless of where a deploy
failed:
  1. backup_database:<name>     for each selected database target
  2. backup_files:<name>        for each selected iis/windows_service target
  3. run_build:<name>           for each selected target with a build_command configured
  4. stop_iis_app_pool:<name> / stop_windows_service:<name>
  5. copy_files:<name>          publish_dir -> that target's directory
  6. run_db_migration:<name>    for each selected database target with migration_scripts_dir
                                  (preferred — see db_ops.run_migration_scripts) or migration_command
  7. start_iis_app_pool:<name> / start_windows_service:<name>
Revert runs the inverse per target, using this run's own recorded `backup_refs` — never a
different run's, and never a target this run didn't itself select.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.engine import make_url

from psycortex.config import get_settings
from psycortex.container import get_repository_provider
from psycortex.domain.entities import DeploymentRun, DeploymentStepResult
from psycortex.domain.enums import CommitteeVerdict, DemandStatus, DeploymentAction, StageStatus
from psycortex.infrastructure.deploy import db_ops, file_ops, iis_ops, process_ops, service_ops

_APPROVED_VERDICTS = {CommitteeVerdict.APROVADO, CommitteeVerdict.APROVADO_COM_RECOMENDACOES}

TARGET_TYPES = ("iis", "windows_service", "database")


@dataclass
class DeploymentStepPlan:
    name: str
    description: str


def get_targets(profile: dict) -> list[dict]:
    """Every target declared in the profile, enabled or not — settings/validation reads this;
    execution should almost always go through enabled_targets instead."""
    return [t for t in (profile.get("targets") or []) if isinstance(t, dict) and t.get("name") and t.get("type") in TARGET_TYPES]


def enabled_targets(profile: dict) -> list[dict]:
    """The targets a human can choose to deploy right now — declared AND enabled. A target can
    exist in the profile with enabled=false (e.g. not yet verified, or intentionally parked)
    without being selectable."""
    return [t for t in get_targets(profile) if t.get("enabled")]


def _target_by_name(profile: dict, name: str) -> dict:
    for t in get_targets(profile):
        if t.get("name") == name:
            return t
    return {}


def demand_artifact_directory(project_slug: str, demand_id: int) -> str | None:
    """The demand-scoped folder application/demand_artifact_service.py wrote this demand's
    approved diff-review files into, if any exist — None for an ordinary free-text demand (never
    a diff review) or one not yet approved/materialized. ADR-0038: when this exists, a database
    target's run_db_migration step uses it in place of that target's manually-configured
    migration_scripts_dir — the whole point being that a human never has to type or remember a
    path for what a specific demand changed; the system already knows precisely. A target's own
    migration_scripts_dir/migration_command remain the fallback for demands with no artifacts
    (an ordinary demand, or one predating this feature) — this coexists with, never replaces,
    manual configuration."""
    demand_dir = get_settings().demand_artifacts_root / project_slug / str(demand_id)
    if not demand_dir.is_dir() or not any(p.is_file() for p in demand_dir.rglob("*")):
        return None
    return str(demand_dir)


def build_plan(
    profile: dict, targets: list[str] | None = None, project_slug: str | None = None, demand_id: int | None = None
) -> list[DeploymentStepPlan]:
    """The ordered list of steps a deploy WOULD run, scoped to `targets` (a list of target
    *names*) — used both to render the confirmation dialog before anything executes and as
    run_deployment's own execution order, so the two can never drift apart. `targets=None` means
    "every enabled target" (the confirmation-dialog's initial preview, before a human narrows it
    down); a real run always passes an explicit list (see start_deployment) so execution never
    silently touches a target the human didn't pick, even if the profile has it enabled.

    `project_slug`/`demand_id` (optional — only the confirmation-dialog preview and the real run
    ever pass them; a bare profile-only preview or a unit test omits them) let a database target's
    migration step resolve `demand_artifact_directory` — see that function's docstring."""
    demand_dir = demand_artifact_directory(project_slug, demand_id) if project_slug and demand_id else None
    available = enabled_targets(profile)
    if targets is not None:
        wanted = set(targets)
        available = [t for t in available if t["name"] in wanted]

    db_targets = [t for t in available if t["type"] == "database"]
    iis_targets = [t for t in available if t["type"] == "iis"]
    svc_targets = [t for t in available if t["type"] == "windows_service"]

    steps: list[DeploymentStepPlan] = []
    for t in db_targets:
        steps.append(DeploymentStepPlan(f"backup_database:{t['name']}", f"Backup do banco de dados '{t['name']}' antes de qualquer mudança."))
    for t in iis_targets:
        steps.append(DeploymentStepPlan(f"backup_files:{t['name']}", f"Backup do diretório web atual de '{t['name']}' ({t.get('physical_path', '?')})."))
    for t in svc_targets:
        steps.append(DeploymentStepPlan(f"backup_files:{t['name']}", f"Backup dos binários atuais do serviço '{t['name']}' ({t.get('install_path', '?')})."))
    for t in db_targets + iis_targets + svc_targets:
        if t.get("build_command"):
            steps.append(DeploymentStepPlan(f"run_build:{t['name']}", f"Build de '{t['name']}': {t['build_command']}"))
    for t in iis_targets:
        steps.append(DeploymentStepPlan(f"stop_iis_app_pool:{t['name']}", f"Parar o app pool '{t.get('app_pool_name', '?')}' ({t['name']})."))
    for t in svc_targets:
        steps.append(DeploymentStepPlan(f"stop_windows_service:{t['name']}", f"Parar o serviço '{t.get('service_name', '?')}' ({t['name']})."))
    for t in iis_targets:
        steps.append(DeploymentStepPlan(f"copy_files:{t['name']}", f"Copiar o build publicado para '{t.get('physical_path', '?')}' ({t['name']})."))
    for t in svc_targets:
        steps.append(DeploymentStepPlan(f"copy_files:{t['name']}", f"Copiar o build publicado para '{t.get('install_path', '?')}' ({t['name']})."))
    for t in db_targets:
        if demand_dir:
            steps.append(DeploymentStepPlan(f"run_db_migration:{t['name']}", f"Migração de banco '{t['name']}': scripts .sql da demanda #{demand_id} ('{demand_dir}')."))
        elif t.get("migration_scripts_dir"):
            steps.append(DeploymentStepPlan(f"run_db_migration:{t['name']}", f"Migração de banco '{t['name']}': scripts .sql em '{t['migration_scripts_dir']}'."))
        elif t.get("migration_command"):
            steps.append(DeploymentStepPlan(f"run_db_migration:{t['name']}", f"Migração de banco '{t['name']}': {t['migration_command']}"))
    for t in iis_targets:
        steps.append(DeploymentStepPlan(f"start_iis_app_pool:{t['name']}", f"Iniciar o app pool '{t.get('app_pool_name', '?')}' ({t['name']})."))
    for t in svc_targets:
        steps.append(DeploymentStepPlan(f"start_windows_service:{t['name']}", f"Iniciar o serviço '{t.get('service_name', '?')}' ({t['name']})."))

    return steps


def _target_signals(target: dict) -> list[str]:
    """Distinct strings whose appearance in a demand's own text plausibly means it touched this
    target — the target's name always counts; app_pool_name/service_name are added too when they
    differ from it (a target is often named exactly after one of those, in which case there's
    nothing extra to add). Signals under 3 characters are dropped — too short to mean anything
    once matched, only noise."""
    signals = {target.get("name", "")}
    signals.add(target.get("app_pool_name", ""))
    signals.add(target.get("service_name", ""))
    return [s for s in signals if len(s) >= 3]


def _text_mentions(text: str, signal: str) -> bool:
    return re.search(r"\b" + re.escape(signal) + r"\b", text, re.IGNORECASE) is not None


def suggest_deployment_targets(profile: dict, demand_text: str) -> list[str]:
    """ADR-0036: which of the profile's *enabled* targets a demand's own text (title +
    description + business_notes) plausibly touched — a starting point the deploy dialog
    pre-checks, never a forced selection. start_deployment still requires an explicit, validated
    `targets` list regardless of what this suggests, so a wrong suggestion here can misinform,
    never misdeploy.

    Matches on word boundaries only — the same lesson ADR-0033 already learned the hard way for
    specialist routing: a plain substring match against a real IIS/service name (often short,
    e.g. "KYC") produces false positives inside unrelated words far too easily, and `\\b` treats
    `_` as a word character, so "KYC" correctly does NOT match text that only mentions "APP_API"
    — the two are different targets."""
    return [t["name"] for t in enabled_targets(profile) if any(_text_mentions(demand_text, s) for s in _target_signals(t))]


def suggested_targets_for_demand(project_slug: str, demand_id: int) -> list[str]:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            raise ValueError(f"Projeto desconhecido: '{project_slug}'. Rode scripts/seed_project.py primeiro.")
        demand = repos.demands.get(demand_id)
        if demand is None:
            raise ValueError("Demanda desconhecida.")
        text = " ".join(filter(None, [demand.title, demand.description, demand.business_notes]))
        return suggest_deployment_targets(project.deployment_profile, text)


@dataclass
class DeploymentGate:
    """`allowed=False` is a hard block no one can override from the deploy dialog. A latest
    Committee verdict that is not an approval (necessita_ajustes, reprovado, rodada_incompleta...)
    is NOT a hard block (decision of 2026-10-14: the human deploying has the final word) — it only
    sets `override_required`, so start_deployment demands who confirms and why, and records both
    as the run's first step."""

    allowed: bool
    reason: str | None = None
    override_required: bool = False
    verdict: str | None = None


def deployment_gate(demand_id: int) -> DeploymentGate:
    """The demand's own status is checked in addition to the verdict, not instead of it: a human
    can reprovar despite any verdict, and a reprovado demand must never be deployable — that one
    stays a hard block, as does a demand that never went through the pipeline/Committee at all.
    Checked here (not just in the UI) since the API route is the real trust boundary."""
    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None:
            return DeploymentGate(False, "Demanda desconhecida.")
        if demand.status == str(DemandStatus.REJECTED):
            return DeploymentGate(False, "Esta demanda foi reprovada — implantação bloqueada.")
        run = repos.pipelines.get_run_by_demand(demand_id)
        if run is None:
            return DeploymentGate(False, "Esta demanda ainda não tem um pipeline executado.")
        decisions = repos.pipelines.list_committee_decisions(run.id)
        if not decisions:
            return DeploymentGate(False, "Esta demanda não passou pelo Comitê Técnico.")
        verdict = str(decisions[-1].consolidated_verdict)
    if verdict in {str(v) for v in _APPROVED_VERDICTS}:
        return DeploymentGate(True, verdict=verdict)
    return DeploymentGate(
        True,
        f"O veredito mais recente do Comitê foi '{verdict}'. Para implantar mesmo assim, informe quem confirma e o motivo.",
        override_required=True,
        verdict=verdict,
    )


def can_deploy(
    demand_id: int, project_id: int, override_by: str | None = None, override_reason: str | None = None
) -> tuple[bool, str | None]:
    gate = deployment_gate(demand_id)
    if not gate.allowed:
        return False, gate.reason
    if gate.override_required and not ((override_by or "").strip() and (override_reason or "").strip()):
        return False, gate.reason
    return True, None


def _points_at_psycortex_own_database(connection_string: str) -> bool:
    """Real incident (2026-09-25): a human editing a target in Settings changed its type from
    "iis" to "database" but left the connection string pointing at PsyCortex's own operational
    database (the same one DATABASE_URL uses) — a plausible mistake (copy/paste a template, or
    reuse a "database I know works" while testing), and a catastrophic one if ever deployed:
    RESTORE DATABASE WITH REPLACE against psycortex's own database would wipe every demand and
    every decision this app has ever recorded, and the SET SINGLE_USER step before it would drop
    every connection the running app itself holds to that database, taking the whole system down
    mid-operation. This is a structural guard, not just an operator-discipline fix — it blocks
    the match at start_deployment regardless of how a self-targeting connection string got into
    the profile."""
    try:
        target = make_url(connection_string)
        own = make_url(get_settings().database_url)
    except Exception:  # noqa: BLE001 — an unparseable string just means "not a match"
        return False
    target_host = (target.host or "").strip().lower()
    own_host = (own.host or "").strip().lower()
    target_db = (target.database or "").strip().lower()
    own_db = (own.database or "").strip().lower()
    if not target_db or not own_db:
        return False
    return target_host == own_host and target_db == own_db


@dataclass
class ConnectionTestResult:
    success: bool
    detail: str
    error: str | None = None
    self_targeting: bool = False


def test_database_connection(connection_string: str) -> ConnectionTestResult:
    """A cheap, read-only connectivity check — meant to be called from Settings before a human
    ever saves a database target's connection string, so a typo/unreachable server/wrong
    credential is caught immediately instead of surfacing for the first time during a real
    deploy's backup_database step. Also re-runs the self-targeting guard (see
    _points_at_psycortex_own_database) so that danger is visible at save time too, not just when
    someone eventually tries to deploy against it."""
    if _points_at_psycortex_own_database(connection_string):
        return ConnectionTestResult(
            success=False,
            detail="",
            error="Esta connection string aponta para o próprio banco de dados do DifSec — nunca pode ser usada como alvo de implantação.",
            self_targeting=True,
        )
    result = db_ops.test_connection(connection_string)
    return ConnectionTestResult(success=result.success, detail=result.detail, error=result.error)


def test_database_connection_for_target(project_slug: str, target_name: str) -> ConnectionTestResult:
    """Tests the *already-stored* connection string for an existing database target — used when
    the Settings form field was left blank ("keep what's saved"), since the frontend never has
    the real secret to send back for a fresh test."""
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            raise ValueError(f"Projeto desconhecido: '{project_slug}'. Rode scripts/seed_project.py primeiro.")
        profile = project.deployment_profile
    target = _target_by_name(profile, target_name)
    if not target or target.get("type") != "database":
        raise ValueError(f"Alvo de banco de dados '{target_name}' não encontrado no perfil do projeto.")
    connection_string = target.get("connection_string", "")
    if not connection_string:
        return ConnectionTestResult(success=False, detail="", error="Nenhuma connection string configurada para este alvo ainda.")
    return test_database_connection(connection_string)


def get_deployment_profile(project_slug: str) -> dict:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            raise ValueError(f"Projeto desconhecido: '{project_slug}'. Rode scripts/seed_project.py primeiro.")
        return project.deployment_profile


def plan_deployment(
    project_slug: str, demand_id: int, targets: list[str] | None = None
) -> tuple[list[DeploymentStepPlan], DeploymentGate]:
    """Raises only for a hard block; a verdict needing override still returns the steps, with
    the gate telling the dialog to ask who confirms and why."""
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            raise ValueError(f"Projeto desconhecido: '{project_slug}'. Rode scripts/seed_project.py primeiro.")
    gate = deployment_gate(demand_id)
    if not gate.allowed:
        raise ValueError(gate.reason)
    return build_plan(project.deployment_profile, targets, project_slug=project_slug, demand_id=demand_id), gate


def _override_step(verdict: str | None, override_by: str, override_reason: str) -> DeploymentStepResult:
    now = _now()
    return DeploymentStepResult(
        name="override_committee_verdict",
        status=StageStatus.COMPLETED,
        started_at=now,
        finished_at=now,
        detail=f"Implantação confirmada por {override_by} apesar do veredito '{verdict}' do Comitê. Motivo: {override_reason}",
    )


def start_deployment(
    project_slug: str,
    demand_id: int,
    targets: list[str] | None = None,
    override_by: str | None = None,
    override_reason: str | None = None,
) -> DeploymentRun:
    """`targets`: the *names* of the profile's enabled targets this specific run should touch —
    e.g. `["KYC"]` on a project whose profile also has 17 other IIS apps and 28 services
    configured, for a demand that only changed that one application. Required to be a non-empty
    subset of enabled_targets(profile)'s names; defaulting to "every enabled target" here (rather
    than requiring the caller to always pass it) would put this function right back to the
    pre-ADR-0034 behavior the incident came from, so no default is offered — the API route always
    resolves this from the human's explicit selection."""
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            raise ValueError(f"Projeto desconhecido: '{project_slug}'. Rode scripts/seed_project.py primeiro.")
        gate = deployment_gate(demand_id)
        allowed, reason = can_deploy(demand_id, project.id, override_by, override_reason)
        if not allowed:
            raise ValueError(reason)
        profile = project.deployment_profile
        available_names = {t["name"] for t in enabled_targets(profile)}
        if not available_names:
            raise ValueError(f"Projeto '{project_slug}' não tem nenhum alvo de implantação habilitado. Configure-os em Configurações.")

        if not targets:
            raise ValueError("Selecione ao menos um alvo para esta implantação.")
        invalid = [t for t in targets if t not in available_names]
        if invalid:
            raise ValueError(
                f"Alvo(s) não configurado(s) ou não habilitado(s) no perfil do projeto: {', '.join(invalid)}."
            )

        selected = [t for t in enabled_targets(profile) if t["name"] in set(targets)]
        self_targeting = [
            t["name"] for t in selected if t["type"] == "database" and _points_at_psycortex_own_database(t.get("connection_string", ""))
        ]
        if self_targeting:
            raise ValueError(
                f"Alvo(s) configurado(s) com a connection string do próprio banco de dados do DifSec — "
                f"implantação bloqueada para evitar substituir os dados da própria aplicação: {', '.join(self_targeting)}. "
                f"Corrija a connection string em Configurações."
            )

        # The override is the run's first logged step, so it shows in the deployment's own
        # step list and survives as long as the run does.
        steps = [_override_step(gate.verdict, override_by.strip(), override_reason.strip())] if gate.override_required else []
        run = repos.deployments.create_run(
            DeploymentRun(
                id=None, project_id=project.id, demand_id=demand_id, action=DeploymentAction.DEPLOY,
                targets=list(targets), steps=steps,
            )
        )
    return run


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _record_step(run: DeploymentRun, name: str, ok: bool, detail: str, error: str | None, started_at: datetime) -> None:
    run.steps.append(
        DeploymentStepResult(
            name=name,
            status=StageStatus.COMPLETED if ok else StageStatus.FAILED,
            started_at=started_at,
            finished_at=_now(),
            detail=detail,
            error=error,
        )
    )


def _execute_step(step_name: str, profile: dict, run: DeploymentRun, project_slug: str) -> bool:
    """Runs exactly one named step (`"<op>:<target_name>"`), appends its DeploymentStepResult to
    `run`, and returns whether it succeeded. Backup steps additionally record into
    run.backup_refs, keyed by target name — the only state revert_deployment reads back later."""
    started_at = _now()
    op, _, target_name = step_name.partition(":")
    target = _target_by_name(profile, target_name)
    publish_dir = target.get("publish_dir", "")

    if op == "backup_database":
        result = db_ops.backup_database(target.get("connection_string", ""), target.get("backup_dir", ""), f"deploy-{run.demand_id}-{target_name}")
        if result.success and result.backup_path:
            run.backup_refs[f"database:{target_name}"] = result.backup_path
        _record_step(run, step_name, result.success, result.detail, result.error, started_at)
        return result.success

    if op == "backup_files":
        source = target.get("physical_path") if target.get("type") == "iis" else target.get("install_path", "")
        result = file_ops.backup_directory(source, target.get("file_backup_dir", ""), f"{target.get('type')}-{run.demand_id}-{target_name}")
        if result.success and result.backup_path:
            run.backup_refs[f"files:{target_name}"] = result.backup_path
        _record_step(run, step_name, result.success, result.detail, result.error, started_at)
        return result.success

    if op == "run_build":
        result = process_ops.run_command(target.get("build_command", ""), cwd=None)
        _record_step(run, step_name, result.success, result.stdout, result.error, started_at)
        return result.success

    if op == "stop_iis_app_pool":
        result = iis_ops.stop_app_pool(target.get("app_pool_name", ""))
        _record_step(run, step_name, result.success, result.detail, result.error, started_at)
        return result.success

    if op == "stop_windows_service":
        result = service_ops.stop_windows_service(target.get("service_name", ""))
        _record_step(run, step_name, result.success, result.detail, result.error, started_at)
        return result.success

    if op == "copy_files":
        dest = target.get("physical_path") if target.get("type") == "iis" else target.get("install_path", "")
        result = file_ops.replace_directory(publish_dir, dest)
        _record_step(run, step_name, result.success, result.detail, result.error, started_at)
        return result.success

    if op == "run_db_migration":
        # ADR-0038: a demand's own materialized artifact folder (if it has one) always takes
        # priority over the target's manually-configured migration_scripts_dir/migration_command
        # — same resolution build_plan already used to describe this step, so what's shown in the
        # confirmation dialog and what actually runs can never drift apart.
        demand_dir = demand_artifact_directory(project_slug, run.demand_id)
        scripts_dir = demand_dir or target.get("migration_scripts_dir")
        if scripts_dir:
            result = db_ops.run_migration_scripts(target.get("connection_string", ""), scripts_dir)
        else:
            result = db_ops.run_migration_command(target.get("migration_command", ""), publish_dir)
        _record_step(run, step_name, result.success, result.detail, result.error, started_at)
        return result.success

    if op == "start_iis_app_pool":
        result = iis_ops.start_app_pool(target.get("app_pool_name", ""))
        _record_step(run, step_name, result.success, result.detail, result.error, started_at)
        return result.success

    if op == "start_windows_service":
        result = service_ops.start_windows_service(target.get("service_name", ""))
        _record_step(run, step_name, result.success, result.detail, result.error, started_at)
        return result.success

    _record_step(run, step_name, False, "", f"Passo desconhecido: '{step_name}'.", started_at)
    return False


def run_deployment(run_id: int) -> None:
    """Executes a pending DeploymentRun's plan in order, committing the step log after every
    single step (one fresh session per step — never one held open for the whole run, which can
    take minutes across a real build+deploy). Stops at the first failure — never attempts a
    later step once one has failed, since the whole point of taking backups first is that a
    partial deploy is always safely revertible, never something to push through."""
    with get_repository_provider() as repos:
        run = repos.deployments.get_run(run_id)
        if run is None:
            return
        project = repos.projects.get_by_id(run.project_id)
        if project is None:
            return
        profile = project.deployment_profile
        targets = run.targets
        project_slug = project.slug

        run.status = StageStatus.RUNNING
        run.started_at = _now()
        repos.deployments.update_run(run)

    for step in build_plan(profile, targets, project_slug=project_slug, demand_id=run.demand_id):
        started_at = _now()
        with get_repository_provider() as repos:
            run = repos.deployments.get_run(run_id)
            try:
                ok = _execute_step(step.name, profile, run, project_slug)
            except Exception as exc:  # noqa: BLE001 — real incident (2026-09-25): an uncaught
                # exception here (e.g. a file read with an unexpected encoding) crashed this
                # background task silently — the run's row was never updated again, leaving it
                # stuck in "running" forever with zero indication anything went wrong, and no way
                # for the human to tell a real failure from a merely slow step. Every step must
                # end in a recorded outcome, success or failure, never a background thread death.
                _record_step(run, step.name, False, "", f"Erro inesperado: {exc}", started_at)
                ok = False
            repos.deployments.update_run(run)
        if not ok:
            break

    with get_repository_provider() as repos:
        run = repos.deployments.get_run(run_id)
        run.status = StageStatus.FAILED if any(s.status == StageStatus.FAILED for s in run.steps) else StageStatus.COMPLETED
        run.finished_at = _now()
        if run.status == StageStatus.FAILED:
            failed = next(s for s in run.steps if s.status == StageStatus.FAILED)
            run.error = f"Passo '{failed.name}' falhou: {failed.error}"
        repos.deployments.update_run(run)


def start_revert(run_id: int) -> DeploymentRun:
    """Creates the new DeploymentRun (action=REVERT) row and marks `run_id` as reverted-by-it —
    the cheap, synchronous half of a revert (a few DB writes), mirroring start_deployment's own
    split from run_deployment. Raises ValueError for every precondition (not a DEPLOY run,
    already reverted, no backups exist) so the API route's `except ValueError` -> 400 handling
    covers this the same way it already does for start_deployment."""
    with get_repository_provider() as repos:
        original = repos.deployments.get_run(run_id)
        if original is None:
            raise ValueError(f"Implantação {run_id} não encontrada.")
        if original.action != DeploymentAction.DEPLOY:
            raise ValueError("Só é possível reverter uma implantação (não outra reversão).")
        if original.reverted_by_run_id is not None:
            raise ValueError("Esta implantação já foi revertida.")
        if not original.backup_refs:
            raise ValueError("Esta implantação não chegou a criar nenhum backup, não há nada para reverter automaticamente.")

        revert_run = repos.deployments.create_run(
            DeploymentRun(id=None, project_id=original.project_id, demand_id=original.demand_id, action=DeploymentAction.REVERT)
        )
        original.reverted_by_run_id = revert_run.id
        repos.deployments.update_run(original)
    return revert_run


def execute_revert(revert_run_id: int) -> None:
    """The actual stop/restore/start steps for a revert run already created by start_revert —
    the background-task half, run exactly like run_deployment (one fresh session per step)."""
    with get_repository_provider() as repos:
        revert_run = repos.deployments.get_run(revert_run_id)
        if revert_run is None or revert_run.action != DeploymentAction.REVERT:
            return
        original = next(
            (r for r in repos.deployments.list_runs_for_project(revert_run.project_id) if r.reverted_by_run_id == revert_run.id),
            None,
        )
        if original is None:
            return
        project = repos.projects.get_by_id(revert_run.project_id)
        profile = project.deployment_profile
        backup_refs = original.backup_refs
        original_targets = original.targets

    _run_revert_steps(revert_run_id, profile, backup_refs, original_targets)


def _run_revert_steps(run_id: int, profile: dict, backup_refs: dict[str, str], original_targets: list[str] | None = None) -> DeploymentRun:
    """Stop/restore/start is scoped to exactly the *named* targets the original run touched, not
    to whatever the profile currently has enabled — a deploy scoped to targets=["APP_DB"]
    never touched IIS, so its revert must never stop/start an app pool that was never part of it.
    Resolves each target's current op-parameters (app_pool_name, physical_path, ...) fresh from
    `profile` by name; a target renamed or removed from the profile since the original deploy
    simply fails that one step (empty name passed to iis_ops/service_ops surfaces as a clear
    error) rather than silently acting on the wrong thing."""
    original_targets = original_targets or []
    iis_names = [n for n in original_targets if _target_by_name(profile, n).get("type") == "iis"]
    svc_names = [n for n in original_targets if _target_by_name(profile, n).get("type") == "windows_service"]

    with get_repository_provider() as repos:
        run = repos.deployments.get_run(run_id)
        run.status = StageStatus.RUNNING
        run.started_at = _now()
        repos.deployments.update_run(run)
        repos.commit()

    ordered: list[tuple[str, callable]] = []
    for name in iis_names:
        t = _target_by_name(profile, name)
        ordered.append((f"stop_iis_app_pool:{name}", lambda t=t: iis_ops.stop_app_pool(t.get("app_pool_name", ""))))
    for name in svc_names:
        t = _target_by_name(profile, name)
        ordered.append((f"stop_windows_service:{name}", lambda t=t: service_ops.stop_windows_service(t.get("service_name", ""))))
    for name in iis_names:
        key = f"files:{name}"
        if key in backup_refs:
            t = _target_by_name(profile, name)
            ordered.append((f"restore_files:{name}", lambda t=t, key=key: file_ops.restore_directory(backup_refs[key], t.get("physical_path", ""))))
    for name in svc_names:
        key = f"files:{name}"
        if key in backup_refs:
            t = _target_by_name(profile, name)
            ordered.append((f"restore_files:{name}", lambda t=t, key=key: file_ops.restore_directory(backup_refs[key], t.get("install_path", ""))))
    for name in original_targets:
        key = f"database:{name}"
        if key in backup_refs:
            t = _target_by_name(profile, name)
            ordered.append((f"restore_database:{name}", lambda t=t, key=key: db_ops.restore_database(t.get("connection_string", ""), backup_refs[key])))
    for name in iis_names:
        t = _target_by_name(profile, name)
        ordered.append((f"start_iis_app_pool:{name}", lambda t=t: iis_ops.start_app_pool(t.get("app_pool_name", ""))))
    for name in svc_names:
        t = _target_by_name(profile, name)
        ordered.append((f"start_windows_service:{name}", lambda t=t: service_ops.start_windows_service(t.get("service_name", ""))))

    for step_name, op in ordered:
        started_at = _now()
        with get_repository_provider() as repos:
            run = repos.deployments.get_run(run_id)
            try:
                result = op()
                _record_step(run, step_name, result.success, getattr(result, "detail", ""), result.error, started_at)
                ok = result.success
            except Exception as exc:  # noqa: BLE001 — same reasoning as run_deployment's loop: a
                # revert step must never crash this background task silently and leave the run
                # stuck in "running" forever.
                _record_step(run, step_name, False, "", f"Erro inesperado: {exc}", started_at)
                ok = False
            repos.deployments.update_run(run)
            repos.commit()
        if not ok:
            break

    with get_repository_provider() as repos:
        run = repos.deployments.get_run(run_id)
        run.status = StageStatus.FAILED if any(s.status == StageStatus.FAILED for s in run.steps) else StageStatus.COMPLETED
        run.finished_at = _now()
        repos.deployments.update_run(run)
        repos.commit()
        return run
