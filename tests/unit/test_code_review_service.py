"""application/code_review_service.py:_build_demand_text — the changed-files list must never be
unbounded. Real incident (2026-10-06): two real demands compared a feature branch against the
wrong base_ref, each producing 6800+ "changed" files and a ~817,000 character description (most
of it just the file list, not the diff) — which is also why most specialists then failed outright
with 500s from the Claude Bridge (prompt far too large).
"""

from __future__ import annotations

from psycortex.application.code_review_service import (
    _MAX_CHANGED_FILES_LISTED,
    _build_demand_text,
    extract_work_item_id_from_branch_name,
)


def test_changed_files_list_is_truncated_past_the_cap():
    changed_files = [f"file_{i}.py" for i in range(_MAX_CHANGED_FILES_LISTED + 50)]

    _title, description = _build_demand_text(
        base_ref="main", head_ref="feature-x", diff_text="diff content", changed_files=changed_files,
        omitted_sensitive_files=[], redacted_secret_patterns=[], truncated=False,
    )

    assert f"- {changed_files[0]}" in description
    assert f"- {changed_files[_MAX_CHANGED_FILES_LISTED - 1]}" in description
    assert f"- {changed_files[_MAX_CHANGED_FILES_LISTED]}" not in description  # first omitted one
    assert "+50 arquivo(s) adicional(is) omitido(s)" in description
    assert f"Arquivos alterados ({len(changed_files)})" in description  # real total still stated


def test_changed_files_list_is_not_touched_when_under_the_cap():
    changed_files = ["app.py", "config.py"]

    _title, description = _build_demand_text(
        base_ref="main", head_ref="feature-x", diff_text="diff content", changed_files=changed_files,
        omitted_sensitive_files=[], redacted_secret_patterns=[], truncated=False,
    )

    assert "- app.py" in description
    assert "- config.py" in description
    assert "omitido" not in description


def test_empty_changed_files_list_keeps_the_existing_placeholder_text():
    _title, description = _build_demand_text(
        base_ref="main", head_ref="feature-x", diff_text="", changed_files=[],
        omitted_sensitive_files=[], redacted_secret_patterns=[], truncated=False,
    )

    assert "(nenhum arquivo alterado detectado)" in description


def test_extracts_r_prefixed_ticket_number_from_the_last_path_segment():
    assert extract_work_item_id_from_branch_name("feature/dev2/R35896") == 35896


def test_extracts_ticket_number_past_an_on_base_suffix():
    assert extract_work_item_id_from_branch_name("Feature/dev1/APP_V009.6.0/R38368-on-develop") == 38368


def test_extracts_a_bare_numeric_ticket_segment_without_r_prefix():
    assert extract_work_item_id_from_branch_name("Hotfix/dev8/LogCadastralOrdenacaoData-on-APP_V009.5.2.12/38055") == 38055


def test_returns_none_when_no_segment_is_a_plausible_ticket_number():
    assert extract_work_item_id_from_branch_name("Hotfix/APP_V009.5.1.8.19") is None


def test_returns_none_for_a_plain_feature_branch_with_no_ticket():
    assert extract_work_item_id_from_branch_name("feature-x") is None
