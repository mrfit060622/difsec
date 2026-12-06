"""Phase 3 acceptance check: POST /demands through the real FastAPI app, using the seeded
'default' project and a monkeypatched fake AIProvider (no real API calls/cost in this test)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from psycortex.domain.ports import CompletionRequest, CompletionResult
from tests.fakes import FakeGraphMemory

IMPLEMENTER_RESPONSE = """```json
{"analysis": "Added input validation.", "components_researched": [], "decision_candidate": null}
```"""

VERDICT = """```json
{"status": "aprovado", "findings": "OK", "risks": "", "recommendations": "", "justification": "Meets checklist."}
```"""


class FakeAIProvider:
    def complete(self, request: CompletionRequest) -> CompletionResult:
        text = IMPLEMENTER_RESPONSE if "Software Engineer" in request.system_prompt else VERDICT
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def test_submit_demand_end_to_end(monkeypatch):
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    # A single shared instance: the pipeline's background task writes through it, and the
    # separate GET .../trace call below must read back the same one.
    graph_memory = FakeGraphMemory()
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: graph_memory)

    from psycortex.main import app

    client = TestClient(app)

    response = client.post(
        "/api/demands",
        json={"project_slug": "default", "title": "Add input validation", "description": "Add input validation to the user registration endpoint."},
    )
    assert response.status_code == 200
    demand_id = response.json()["demand_id"]

    trace = client.get(f"/api/projects/default/demands/{demand_id}/trace").json()
    assert trace["demand"]["status"] == "completed"

    stage_types = [s["stage_type"] for s in trace["stages"]]
    assert stage_types == [
        "intake",
        "routing",
        "specialist_execution",
        "committee",
        "documentation",
        "knowledge_registration",
        "mentor",
        "completion",
    ]

    assert len(trace["specialist_executions"]) >= 1
    assert len(trace["committee_decisions"]) == 1
    assert trace["committee_decisions"][0]["consolidated_verdict"] == "aprovado"

    doc_types = {d["doc_type"] for d in trace["documents"]}
    assert doc_types == {"committee_opinion", "daily_study"}
    assert all("html" in d["rendered_formats"] for d in trace["documents"])

    this_demand_learning = [e for e in trace["learning_history"] if e["source_demand_id"] == demand_id]
    assert len(this_demand_learning) == 1
