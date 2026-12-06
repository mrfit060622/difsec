"""Renders whichever templates apply to a completed demand as Markdown+frontmatter (via Jinja2
templates under projects/<slug>/templates/), then calls the vendored docgen engine to validate
and export them — the same validate -> parse -> export entry point the source system used,
unchanged.
"""

from __future__ import annotations

from pathlib import Path

from psycortex.domain.entities import AuditFinding, AuditRun, CommitteeDecision, Demand, DocumentArtifact
from psycortex.domain.enums import DocType
from psycortex.domain.ports import DocgenPort, DocumentRepository

_RENDER_FORMATS = ["markdown", "html"]


def _render_and_persist(
    docgen_engine: DocgenPort,
    document_repo: DocumentRepository,
    project_slug: str,
    project_id: int,
    demand_id: int | None,
    output_dir: Path,
    output_subdir: str,
    template_name: str,
    template_context: dict,
    doc_type: DocType,
    title: str,
    slug: str,
) -> DocumentArtifact:
    markdown_source = docgen_engine.render_template(project_slug, template_name, template_context)
    rendered = docgen_engine.render(markdown_source, _RENDER_FORMATS, Path(output_dir) / project_slug / output_subdir, slug, project_slug)

    document = DocumentArtifact(
        id=None,
        project_id=project_id,
        demand_id=demand_id,
        doc_type=doc_type,
        title=title,
        source_markdown=markdown_source,
        rendered_formats=rendered,
    )
    return document_repo.add_document(document)


def generate_committee_opinion_document(
    docgen_engine: DocgenPort,
    document_repo: DocumentRepository,
    project_slug: str,
    project_id: int,
    demand: Demand,
    decision: CommitteeDecision,
    output_dir: Path,
    playbook_names_by_specialist_key: dict[str, list[str]] | None = None,
) -> DocumentArtifact:
    """`playbook_names_by_specialist_key` is optional, resolved-by-the-caller enrichment (a
    specialist_execution's `playbook_snapshot_hash` -> `PlaybookSnapshot.playbook_ids`, per
    ADR-0009) — this function stays a pure render+persist step, never doing its own repository
    lookups. Defaults to no playbook references at all, which every template already renders
    sensibly (the default project's own `committee_opinion.md.j2` doesn't reference this context
    key at all; a project-specific template, like `projects/legacy-app/`'s, may use it)."""
    return _render_and_persist(
        docgen_engine,
        document_repo,
        project_slug,
        project_id,
        demand.id,
        output_dir,
        output_subdir=str(demand.id),
        template_name="committee_opinion.md.j2",
        template_context={"demand": demand, "decision": decision, "playbook_names_by_specialist_key": playbook_names_by_specialist_key or {}},
        doc_type=DocType.COMMITTEE_OPINION,
        title=f"Parecer do Comitê: {demand.title} (rodada {decision.round_number})",
        slug=f"committee-opinion-{demand.id}-round-{decision.round_number}",
    )


def generate_daily_study_document(
    docgen_engine: DocgenPort,
    document_repo: DocumentRepository,
    project_slug: str,
    project_id: int,
    demand: Demand,
    theme: str,
    level: int,
    selection_criterion: str,
    study_markdown: str,
    output_dir: Path,
) -> DocumentArtifact:
    return _render_and_persist(
        docgen_engine,
        document_repo,
        project_slug,
        project_id,
        demand.id,
        output_dir,
        output_subdir=str(demand.id),
        template_name="daily_study.md.j2",
        template_context={
            "demand": demand,
            "theme": theme,
            "level": level,
            "selection_criterion": selection_criterion,
            "study_markdown": study_markdown,
        },
        doc_type=DocType.DAILY_STUDY,
        title=f"Estudo do Dia: {theme}",
        slug=f"daily-study-{demand.id}",
    )


def generate_audit_report_document(
    docgen_engine: DocgenPort,
    document_repo: DocumentRepository,
    project_slug: str,
    project_id: int,
    run: AuditRun,
    findings: list[AuditFinding],
    output_dir: Path,
) -> DocumentArtifact:
    """Módulo 09 (Auditor, ADR-0011): the proactive-scan counterpart to
    generate_committee_opinion_document — one document per completed AuditRun, never tied to a
    Demand. `findings` is expected already sorted worst-severity-first (the same ordering
    application/audit_service.py:get_audit_run_detail already applies) — this stays a pure
    render+persist step, same "no repository lookups of its own" contract as the other two
    generators above.
    """
    return _render_and_persist(
        docgen_engine,
        document_repo,
        project_slug,
        project_id,
        demand_id=None,
        output_dir=output_dir,
        output_subdir=f"audits/{run.id}",
        template_name="audit_report.md.j2",
        template_context={"run": run, "findings": findings},
        doc_type=DocType.AUDIT_REPORT,
        title=f"Relatório de Auditoria: {project_slug} (execução #{run.id})",
        slug=f"audit-report-{run.id}",
    )
