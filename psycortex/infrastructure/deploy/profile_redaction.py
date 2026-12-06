"""Project.deployment_profile can legally hold real database connection strings — one per target
of type "database" (profile["targets"][i]["connection_string"]) — a secret, in practice, whenever
that target's database isn't reachable via Windows Integrated Auth. Every read path that sends a
Project out over the API (routes_projects.py's list/PATCH-response) must redact it first; only
the write path (the PATCH request body itself) ever sees the real value, and only
application/deployment_service.py ever reads the real value back out of the database for actual
use.
"""

from __future__ import annotations

import copy

from psycortex.domain.entities import Project
from psycortex.infrastructure.net.url_redaction import redact_url_credentials


def redact_deployment_profile(profile: dict) -> dict:
    if not profile:
        return profile
    redacted = copy.deepcopy(profile)
    for target in redacted.get("targets") or []:
        if not isinstance(target, dict):
            continue
        connection_string = target.get("connection_string")
        if connection_string:
            target["connection_string"] = redact_url_credentials(connection_string)
            target["connection_string_configured"] = True
    return redacted


def _merge_targets(old_targets: list, new_targets: list) -> list:
    """`new_targets` (the PATCH body's whole `targets` array — a settings form always resends the
    full list, since it's the only sane way to add/remove/reorder targets) is matched to
    `old_targets` by `name`. Each matched target is taken from `new_targets` *wholesale* — not
    deep-merged field-by-field against the old record — except for `connection_string`, which is
    pulled back from the old record only when the new one omits/empties it (that's what lets a
    form round-trip a database target's redacted connection_string back through PATCH without
    overwriting the real stored value, as long as it omits connection_string when the human
    didn't type a new one).

    Real incident (2026-09-25): this used to run the same generic deep-merge as the rest of the
    profile (merge_deployment_profile), which preserves any field present in the old record but
    absent from the new one — correct for the top-level profile, wrong for a single target that
    just changed *type*. The Settings form deliberately stops sending a target's previous type's
    fields once its Tipo changes (an "iis" target's app_pool_name/physical_path have no meaning
    once it's a "database" target) — deep-merging silently resurrected those stale fields from
    the old record every single save, which is how a database target ended up carrying a
    leftover app_pool_name/physical_path from the IIS site it used to be, indefinitely, no matter
    how many times the human "fixed" it in the form."""
    old_by_name = {t.get("name"): t for t in old_targets if isinstance(t, dict) and t.get("name")}
    merged: list = []
    for new_target in new_targets:
        if not isinstance(new_target, dict):
            continue
        result = {k: v for k, v in new_target.items() if k != "connection_string_configured"}
        old_target = old_by_name.get(new_target.get("name"))
        if old_target and not result.get("connection_string") and old_target.get("connection_string"):
            result["connection_string"] = old_target["connection_string"]
        merged.append(result)
    return merged


def merge_deployment_profile(old_profile: dict, new_profile: dict) -> dict:
    """Deep-merges `new_profile` (a PATCH request body) onto `old_profile` (what's already
    stored) — a key present in `new_profile` overrides, a key simply absent is left as it was.
    This, not a raw replace, is what makes it safe for a settings form to round-trip a profile it
    fetched via GET (where every target's connection_string was already redacted) back through
    PATCH: as long as the caller omits connection_string when the user didn't type a new one (the
    Settings page does), the real stored value here is never touched.

    `connection_string_configured` is profile_redaction's own synthetic display-only flag (added
    by redact_deployment_profile, never a real profile field) — stripped here so it never gets
    persisted as if it meant something.
    """
    merged = copy.deepcopy(old_profile) or {}
    for key, new_value in (new_profile or {}).items():
        if key == "targets" and isinstance(new_value, list):
            merged["targets"] = _merge_targets(merged.get("targets") or [], new_value)
        elif isinstance(new_value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_deployment_profile(merged[key], new_value)
        else:
            merged[key] = new_value
    merged.pop("connection_string_configured", None)
    return merged


def project_for_api(project: Project) -> Project:
    """Returns a shallow copy of `project` safe to jsonable_encoder() into an API response —
    every other field is already non-secret (repository_path/github_repo are local paths, not
    credentials)."""
    return Project(
        id=project.id,
        slug=project.slug,
        name=project.name,
        docgen_config=project.docgen_config,
        repository_path=project.repository_path,
        github_repo=project.github_repo,
        mentor_review_mode_enabled=project.mentor_review_mode_enabled,
        git_diff_trigger_mode=project.git_diff_trigger_mode,
        deployment_profile=redact_deployment_profile(project.deployment_profile),
        specialist_concurrency=project.specialist_concurrency,
        created_at=project.created_at,
    )
