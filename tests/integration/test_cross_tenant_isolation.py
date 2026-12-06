"""ADR-0010's own regression test, written only once the fix existed (deliberately deferred in
the ADR itself — writing it against the old behavior would have either normalized the leak or
sat unfixed as an xfail with no driving design). Covers the 4 routes Finding B identified:
GET .../demands/{id}, GET .../demands/{id}/trace, the dashboard equivalent, and document
download — all previously resolved by raw id with no project check.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from psycortex.domain.ports import CompletionRequest, CompletionResult
from tests.fakes import FakeGraphMemory

IMPLEMENTER_RESPONSE = """```json
{"analysis": "Added a thing.", "components_researched": [], "decision_candidate": null}
```"""
VERDICT = """```json
{"status": "aprovado", "findings": "OK", "risks": "", "recommendations": "", "justification": "Fine."}
```"""


class FakeAIProvider:
    def complete(self, request: CompletionRequest) -> CompletionResult:
        text = IMPLEMENTER_RESPONSE if "Software Engineer" in request.system_prompt else VERDICT
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def _submit_and_run(client: TestClient, project_slug: str, title: str) -> int:
    response = client.post(
        "/api/demands", json={"project_slug": project_slug, "title": title, "description": "Cross-tenant isolation test fixture."}
    )
    assert response.status_code == 200
    return response.json()["demand_id"]


def test_cross_tenant_reads_404_not_leak(monkeypatch):
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    graph_memory = FakeGraphMemory()
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: graph_memory)

    from psycortex.application.demand_service import ensure_project
    from psycortex.main import app

    tenant_b_slug = "tenant-b-isolation-test"
    ensure_project(tenant_b_slug)
    client = TestClient(app)

    demand_id = _submit_and_run(client, "default", "Tenant A's private demand")

    # Same resource, wrong tenant in the URL — must read as "not found", not "forbidden" (a 403
    # would confirm the id exists to a caller who has no business knowing that) and must never
    # return tenant A's data.
    assert client.get(f"/api/projects/{tenant_b_slug}/demands/{demand_id}").status_code == 404
    assert client.get(f"/api/projects/{tenant_b_slug}/demands/{demand_id}/trace").status_code == 404
    assert client.get(f"/projects/{tenant_b_slug}/demands/{demand_id}").status_code == 404

    # Same resource, correct tenant — still works.
    assert client.get(f"/api/projects/default/demands/{demand_id}").status_code == 200
    assert client.get(f"/projects/default/demands/{demand_id}").status_code == 200


def test_cross_tenant_document_download_404s(monkeypatch):
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    graph_memory = FakeGraphMemory()
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: graph_memory)

    from psycortex.application.demand_service import ensure_project
    from psycortex.infrastructure.db.base import session_scope
    from psycortex.infrastructure.db.repositories import SqlDocumentRepository
    from psycortex.main import app

    tenant_b_slug = "tenant-b-isolation-test-docs"
    ensure_project(tenant_b_slug)
    client = TestClient(app)

    demand_id = _submit_and_run(client, "default", "Tenant A's demand with documents")

    with session_scope() as session:
        documents = SqlDocumentRepository(session).list_documents_for_demand(demand_id)
    assert documents, "expected at least one document artifact from the pipeline run"
    document_id = documents[0].id
    doc_format = next(iter(documents[0].rendered_formats))

    assert client.get(f"/projects/{tenant_b_slug}/documents/{document_id}/download", params={"format": doc_format}).status_code == 404
    assert client.get(f"/projects/default/documents/{document_id}/download", params={"format": doc_format}).status_code == 200
