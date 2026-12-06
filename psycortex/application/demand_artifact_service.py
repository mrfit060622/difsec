"""Materializes a demand's DemandFileArtifact rows (domain/entities.py) to disk, once the demand
is actually approved — never at submission. For a git-diff artifact, this is also where the full
file content is fetched for the first time (`git show <analyzed_commit>:<file_path>`); a
pasted-diff artifact already has its content from submission, only the disk write is new here.

Every file lands under `{demand_artifacts_root}/{project_slug}/{demand_id}/{file_path}` — one
folder per demand is what makes "the deploy dialog only ever shows this demand's own files" true
without any extra filtering logic (see application/deployment_service.py:demand_artifacts_dir).

Called as a best-effort, non-fatal hook from application/demand_service.py right after a demand
becomes DemandStatus.COMPLETED — same contract as _maybe_generate_mentor_review: a failure here
must never affect the demand's own outcome, since by the time this runs the Committee's verdict is
already final and durable.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from psycortex.config import get_settings
from psycortex.container import get_repository_provider, get_repository_source
from psycortex.infrastructure.vcs.git_diff_reader import read_file_at_ref

logger = logging.getLogger(__name__)


def materialize_demand_artifacts(project_slug: str, demand_id: int) -> None:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            return
        demand = repos.demands.get(demand_id)
        if demand is None:
            return
        artifacts = repos.demand_file_artifacts.list_for_demand(demand_id)
        if not artifacts:
            return

        repository_path = None
        if any(a.content is None for a in artifacts):
            source = get_repository_source().fetch_local_path(project)
            repository_path = Path(source) if source else None

        demand_dir = get_settings().demand_artifacts_root / project_slug / str(demand_id)

        for artifact in artifacts:
            content = artifact.content
            if content is None:
                # git_diff artifact: never fetched before now (see this module's docstring for
                # why) — analyzed_commit is the exact pinned SHA the review actually analyzed,
                # never the branch name (which could have moved since).
                if not demand.analyzed_commit or repository_path is None:
                    logger.warning(
                        "demand=%s artifact=%s could not be materialized: no analyzed_commit or repository unavailable",
                        demand_id, artifact.file_path,
                    )
                    continue
                content = read_file_at_ref(repository_path, demand.analyzed_commit, artifact.file_path)
                if content is None:
                    logger.info(
                        "demand=%s artifact=%s not present at commit=%s (deleted?) — nothing to materialize",
                        demand_id, artifact.file_path, demand.analyzed_commit,
                    )
                    continue
                repos.demand_file_artifacts.update_content(artifact.id, content)

            dest = demand_dir / artifact.file_path
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")
            except OSError as exc:
                logger.warning("demand=%s artifact=%s failed to write to '%s': %s", demand_id, artifact.file_path, dest, exc)
                continue
            repos.demand_file_artifacts.mark_written(artifact.id, datetime.now(timezone.utc))
