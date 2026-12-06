"""One-off script: runs a real Auditor pass against the yofi repo (real Anthropic API — costs
money). Assumes projects/default/project.yaml repository_path already points at a local yofi
checkout and scripts/seed_project.py default has been re-run.

Usage:
    .venv/Scripts/python.exe scripts/run_yofi_audit.py
"""

from __future__ import annotations

from psycortex.application.audit_service import get_audit_run_detail, run_audit, start_audit_run
from psycortex.config import get_settings
from psycortex.logging_config import configure_logging


def main() -> None:
    configure_logging()
    settings = get_settings()
    if not settings.anthropic_api_key:
        raise SystemExit("ANTHROPIC_API_KEY is not set in .env.")

    run = start_audit_run("default")
    print(f"Started audit run #{run.id}, running (this calls the real Anthropic API)...")

    run_audit(run.id)

    detail = get_audit_run_detail(run.id, run.project_id)
    print(f"\nAudit run #{run.id}: status={detail['run'].status}")
    print(f"Findings: {len(detail['findings'])}")
    for finding in detail["findings"]:
        print(f"  - [{finding.severity}] {finding.specialist_key} ({finding.category}) @ {finding.location}: {finding.description}")

    report_dir = settings.docs_output_dir / "audits" / str(run.id)
    print(f"\nReport (if rendering succeeded): {report_dir}")


if __name__ == "__main__":
    main()
