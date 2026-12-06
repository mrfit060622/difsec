"""PLANO-DIFSEC E6 closing — the team's PRs found by polling (no webhooks), reviewed once per commit,
always left for a human to decide.

Azure DevOps and the review pipeline are fakes here; the queue, the cycle log and the locks run on
a throwaway SQLite (tests/conftest.py refuses the real database).
"""

from __future__ import annotations

import ast
import json
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from psycortex.application import code_review_service, demand_service
from psycortex.application import pr_polling_service as polling
from psycortex.application import review_publication_service as publication
from psycortex.infrastructure.db import base, models as m, repository_provider
from psycortex.infrastructure.db.difsec_models import CicloPollingPrModel, FilaRevisaoPrModel
from psycortex.infrastructure.db.rule_catalog_repository import SqlRuleCatalogRepository
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from psycortex.infrastructure.db.base import Base
from psycortex.infrastructure.db.difsec_models import DifSecBase

TEAM = [
    "dev1@exemplo.com.br", "dev2@exemplo.com.br", "dev3@exemplo.com.br", "dev4@exemplo.com.br",
    "dev5@exemplo.com.br", "dev6@exemplo.com.br", "dev7@exemplo.com.br",
]
AZURE_URL = "https://dev.azure.com/acme-org/AcmeProject/_git/LegacyApp"
NOW = datetime(2026, 10, 24, 12, 0, 0)
OLD_PUSH = "2026-10-24T11:30:00Z"  # 30 minutes before NOW: stable


def _pr(number: int, creator: str, commit: str, display: str = "Alguém", push: str = OLD_PUSH) -> dict:
    return {
        "id": number, "status": "active", "source_commit": commit, "target_commit": "t" * 40,
        "source_branch": f"feature/{number}", "target_branch": "develop", "repository_id": "repo-guid",
        "created_by": display, "created_by_unique_name": creator, "created_by_id": f"guid-{creator}",
        "_push": push,
    }


class FakeAzure:
    def __init__(self):
        self.prs: list[dict] = []
        self.calls: list[str] = []
        self.list_error: Exception | None = None

    def list_active_pull_requests(self, organization, project, repository_id):
        self.calls.append("list")
        if self.list_error:
            raise self.list_error
        return [dict(p) for p in self.prs]

    def get_last_push_date(self, organization, project, repository_id, pull_request_id):
        self.calls.append("push_date")
        return next(p["_push"] for p in self.prs if p["id"] == pull_request_id)

    def list_pull_request_work_item_ids(self, organization, project, repository_id, pull_request_id):
        return [456]

    def get_repository_pull_request(self, organization, project, repository, pull_request_id):
        self.calls.append("get_pr")
        return None

    def __getattr__(self, name):
        # Any write the polling might attempt (comment, status, vote, completion) is a failure.
        raise AssertionError(f"o polling não deveria chamar {name}")


def _file_db(path: Path):
    """Like the E4 suite's database, but in a file with one connection per thread: the polling
    reviews PRs concurrently, which a single shared in-memory connection can't stand for."""
    engine = create_engine(
        f"sqlite:///{path.as_posix()}", connect_args={"check_same_thread": False, "timeout": 30},
    ).execution_options(schema_translate_map={"difsec": None})
    Base.metadata.create_all(engine)
    DifSecBase.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def env(monkeypatch, tmp_path):
    factory = _file_db(tmp_path / "polling.db")
    monkeypatch.setattr(repository_provider, "SessionLocal", factory)
    with factory() as s:
        repo = SqlRuleCatalogRepository(s)
        for chave, valor in {
            "PollingPrsAtivo": "true", "EquipeRevisaoPr": json.dumps(TEAM), "IntervaloPollingMinutos": "15",
            "ConcorrenciaRevisoesPr": "2", "MinutosEstabilidadeCommit": "10", "PollingTravaAte": "",
        }.items():
            repo.set_config(chave, valor)
        project = m.ProjectModel(slug="legacyapp", name="LegacyApp", github_repo=AZURE_URL, repository_path="C:/GIT")
        s.add(project)
        s.commit()
    azure = FakeAzure()
    monkeypatch.setattr(polling, "get_azure_devops_client", lambda: azure)
    monkeypatch.setattr(publication, "get_azure_devops_client", lambda: azure)

    reviews: list[tuple[str, str]] = []
    behavior = {"fail": set(), "block": None}

    def fake_submit(project_slug, base_ref, head_ref, origin=None, origin_context=""):
        number = int(head_ref.split("/")[-1])
        if number in behavior["fail"]:
            raise ValueError(f"ref {head_ref} não encontrada")
        commit = next(p["source_commit"] for p in azure.prs if p["id"] == number)
        with factory() as s:
            demand = m.DemandModel(project_id=1, title=f"Revisão {head_ref}", description="", status="pending", analyzed_commit=commit)
            s.add(demand)
            s.commit()
            reviews.append((head_ref, commit))
            demand_id = demand.id
        with repository_provider.SqlRepositoryProvider() as repos:
            return repos.demands.get(demand_id)

    def fake_pipeline(demand_id):
        if behavior["block"] is not None:
            behavior["block"].wait(5)
        with factory() as s:
            # A review always stops for a human; it never approves, rejects or completes anything.
            s.get(m.DemandModel, demand_id).status = "needs_human_review"
            s.commit()

    monkeypatch.setattr(code_review_service, "submit_git_diff_review", fake_submit)
    monkeypatch.setattr(demand_service, "run_pipeline_for_demand", fake_pipeline)

    class Env:
        pass

    e = Env()
    e.factory, e.azure, e.reviews, e.behavior = factory, azure, reviews, behavior
    return e


def _queue(env) -> list[tuple[int, str, str]]:
    with env.factory() as s:
        return [(r.pr_numero, r.commit_hash[:4], r.estado) for r in s.execute(select(FilaRevisaoPrModel).order_by(FilaRevisaoPrModel.fila_id)).scalars()]


def _set(env, chave, valor):
    with env.factory() as s:
        SqlRuleCatalogRepository(s).set_config(chave, valor)
        s.commit()


# --- 1-3. The team filter --------------------------------------------------------------------

def test_prs_of_the_seven_team_members_are_eligible(env):
    env.azure.prs = [_pr(i + 1, email, f"{i}" * 40) for i, email in enumerate(TEAM)]
    _set(env, "ConcorrenciaRevisoesPr", "7")
    result = polling.run_cycle(NOW)
    assert (result.encontradas, result.elegiveis, result.processadas) == (7, 7, 7)
    assert sorted(h for h, _ in env.reviews) == sorted(f"feature/{i + 1}" for i in range(7))


def test_prs_of_anyone_else_are_ignored(env):
    env.azure.prs = [_pr(1, "dev2@exemplo.com.br", "a" * 40), _pr(2, "terceiro@exemplo.com.br", "b" * 40),
                     _pr(3, "dev2@outraempresa.com.br", "c" * 40), _pr(4, "", "d" * 40)]
    result = polling.run_cycle(NOW)
    assert (result.encontradas, result.elegiveis, result.ignoradas, result.processadas) == (4, 1, 3, 1)
    assert [h for h, _ in env.reviews] == ["feature/1"]


def test_the_identity_is_matched_by_unique_name_not_display_name():
    members = frozenset(TEAM)
    # uniqueName is the e-mail/UPN Azure DevOps returns for the creator (checked against the
    # real API on 2026-10-24); case doesn't matter.
    assert polling.is_team_pr({"created_by_unique_name": "dev5@exemplo.com.br"}, members)
    # A display name that happens to match a member is not an identity.
    assert not polling.is_team_pr({"created_by": "dev5@exemplo.com.br", "created_by_unique_name": "x@y"}, members)
    assert not polling.is_team_pr({"created_by_unique_name": "dev5"}, members)


def test_the_team_lives_in_one_configuration_key(env):
    env.azure.prs = [_pr(1, "novo@exemplo.com.br", "a" * 40)]
    assert polling.run_cycle(NOW).elegiveis == 0
    _set(env, "EquipeRevisaoPr", json.dumps(TEAM + ["novo@exemplo.com.br"]))
    _set(env, "PollingTravaAte", "")
    assert polling.run_cycle(NOW + timedelta(minutes=15)).elegiveis == 1
    _set(env, "EquipeRevisaoPr", "isto não é JSON")
    assert polling.run_cycle(NOW + timedelta(minutes=30)).elegiveis == 0  # never a guess


# --- 4. Every 15 minutes, with the log of the last run ---------------------------------------

def test_the_loop_runs_a_cycle_then_waits_the_configured_interval(env):
    assert polling.interval_seconds() == 15 * 60
    waits, cycles = [], []

    class _Stop:
        def wait(self, seconds):
            waits.append(seconds)
            return len(waits) > 3

        def is_set(self):
            return False

    polling.polling_loop(_Stop(), cycle=lambda: cycles.append(1), interval=polling.interval_seconds, initial_delay=60)
    assert waits == [60, 900, 900, 900] and len(cycles) == 3


def test_the_default_interval_is_15_minutes_and_the_cycle_is_logged(env):
    _set(env, "IntervaloPollingMinutos", "")
    assert polling.interval_seconds() == 900
    env.azure.prs = [_pr(1, "dev2@exemplo.com.br", "a" * 40), _pr(2, "fora@x.com", "b" * 40)]
    polling.run_cycle(NOW)
    with env.factory() as s:
        last = s.execute(select(CicloPollingPrModel).order_by(CicloPollingPrModel.ciclo_id.desc())).scalars().first()
    assert (last.encontradas, last.elegiveis, last.processadas, last.ignoradas, last.falhas) == (2, 1, 1, 1, 0)
    assert last.finalizado_em is not None


def test_nothing_is_polled_while_the_switch_is_off(env):
    _set(env, "PollingPrsAtivo", "false")
    result = polling.run_cycle(NOW)
    assert not result.executado and "desligado" in result.motivo
    assert env.azure.calls == []


# --- 5-9. Several PRs, no duplicates, new commits, failures, overlap -------------------------

def test_several_prs_are_processed_in_the_same_cycle(env):
    env.azure.prs = [_pr(1, TEAM[0], "a" * 40), _pr(2, TEAM[1], "b" * 40)]
    assert polling.run_cycle(NOW).processadas == 2
    assert _queue(env) == [(1, "aaaa", "concluida"), (2, "bbbb", "concluida")]


def test_the_same_pr_and_commit_is_never_reviewed_twice(env):
    env.azure.prs = [_pr(1, TEAM[0], "a" * 40)]
    polling.run_cycle(NOW)
    second = polling.run_cycle(NOW + timedelta(minutes=15))
    assert second.processadas == 0 and len(env.reviews) == 1
    assert len(_queue(env)) == 1


def test_a_commit_already_reviewed_through_the_old_webhook_is_not_reviewed_again(env):
    env.azure.prs = [_pr(1, TEAM[0], "a" * 40)]
    with env.factory() as s:
        s.add(m.DemandModel(project_id=1, title="via webhook", description="", status="needs_human_review",
                            analyzed_commit="a" * 40, external_reference_key="azure_devops:pr:repo-guid:1"))
        s.commit()
    result = polling.run_cycle(NOW)
    assert env.reviews == [] and result.ignoradas == 1
    assert _queue(env) == [(1, "aaaa", "concluida")]


def test_a_new_commit_gets_a_new_review_and_the_old_analysis_is_flagged(env):
    env.azure.prs = [_pr(1, TEAM[0], "a" * 40)]
    polling.run_cycle(NOW)
    env.azure.prs = [_pr(1, TEAM[0], "c" * 40)]
    polling.run_cycle(NOW + timedelta(minutes=15))
    assert [c for _, c in env.reviews] == ["a" * 40, "c" * 40]
    with env.factory() as s:
        # The first analysis still waits for its human; it is flagged, never re-decided.
        assert s.query(m.SystemWarningModel).count() == 1
        statuses = [d.status for d in s.query(m.DemandModel).order_by(m.DemandModel.id)]
    assert statuses == ["needs_human_review", "needs_human_review"]


def test_a_commit_is_reviewed_only_after_10_minutes_without_change(env):
    env.azure.prs = [_pr(1, TEAM[0], "a" * 40, push="2026-10-24T11:55:00Z")]  # 5 minutes before NOW
    first = polling.run_cycle(NOW)
    assert (first.processadas, first.aguardando) == (0, 1) and env.reviews == []
    # Pushed again before it settled: the old commit is superseded, the new one waits its turn.
    env.azure.prs = [_pr(1, TEAM[0], "b" * 40, push="2026-10-24T12:10:00Z")]
    polling.run_cycle(NOW + timedelta(minutes=15))
    assert _queue(env) == [(1, "aaaa", "ignorada"), (1, "bbbb", "pendente")]
    assert polling.run_cycle(NOW + timedelta(minutes=30)).processadas == 1
    assert [c for _, c in env.reviews] == ["b" * 40]


def test_one_failing_pr_doesnt_stop_the_batch_and_is_retried_later(env):
    env.azure.prs = [_pr(1, TEAM[0], "a" * 40), _pr(2, TEAM[1], "b" * 40)]
    env.behavior["fail"] = {1}
    result = polling.run_cycle(NOW)
    assert (result.processadas, result.falhas) == (1, 1)
    assert _queue(env) == [(1, "aaaa", "falhou"), (2, "bbbb", "concluida")]
    with env.factory() as s:
        log = s.execute(select(CicloPollingPrModel)).scalars().one()
        assert log.falhas == 1 and "não encontrada" in log.detalhe

    env.behavior["fail"] = set()
    assert polling.run_cycle(NOW + timedelta(minutes=15)).processadas == 1
    assert _queue(env)[0] == (1, "aaaa", "concluida")


def test_a_pr_that_keeps_failing_stops_being_retried(env):
    env.azure.prs = [_pr(1, TEAM[0], "a" * 40)]
    env.behavior["fail"] = {1}
    for i in range(polling.MAX_TENTATIVAS + 2):
        polling.run_cycle(NOW + timedelta(minutes=15 * i))
    with env.factory() as s:
        item = s.execute(select(FilaRevisaoPrModel)).scalars().one()
    assert (item.estado, item.tentativas) == ("falhou", polling.MAX_TENTATIVAS)


def test_a_cycle_never_overlaps_another_one(env):
    env.azure.prs = [_pr(1, TEAM[0], "a" * 40)]
    env.behavior["block"] = threading.Event()
    results = {}
    first = threading.Thread(target=lambda: results.setdefault("primeiro", polling.run_cycle(NOW)))
    first.start()
    for _ in range(100):
        if env.reviews:
            break
        threading.Event().wait(0.05)
    second = polling.run_cycle(NOW)  # while the first one is still reviewing
    env.behavior["block"].set()
    first.join(10)
    assert not second.executado and "em andamento" in second.motivo
    assert results["primeiro"].processadas == 1 and len(env.reviews) == 1


def test_the_concurrency_limit_bounds_the_work_of_a_cycle(env):
    env.azure.prs = [_pr(i, TEAM[i % 7], f"{i:x}" * 40) for i in range(1, 6)]
    result = polling.run_cycle(NOW)
    assert (result.processadas, result.aguardando) == (2, 3)
    assert [e for *_, e in _queue(env)].count("pendente") == 3
    assert polling.run_cycle(NOW + timedelta(minutes=15)).processadas == 2


def test_a_claimed_item_is_not_claimed_again(env):
    env.azure.prs = [_pr(1, TEAM[0], "a" * 40, push="2026-10-24T11:55:00Z")]
    polling.run_cycle(NOW)  # queued, waiting for stability
    with env.factory() as s:
        provider = repository_provider.SqlRepositoryProvider()
        provider._session = s
        [item] = provider.difsec.list_queue_items()
        assert provider.difsec.claim_queue_item(item.fila_id, NOW, NOW + timedelta(hours=2), 3) is True
        assert provider.difsec.claim_queue_item(item.fila_id, NOW, NOW + timedelta(hours=2), 3) is False
        # A lease that ran out (the process died) can be taken over.
        assert provider.difsec.claim_queue_item(item.fila_id, NOW + timedelta(hours=3), NOW + timedelta(hours=5), 3) is True


def test_prs_completed_abandoned_or_no_longer_eligible_get_no_new_review(env):
    env.azure.prs = [_pr(1, TEAM[0], "a" * 40), _pr(2, TEAM[1], "b" * 40, push="2026-10-24T11:58:00Z")]
    polling.run_cycle(NOW)
    env.azure.prs = []  # both left the active list (completed or abandoned on Azure DevOps)
    polling.run_cycle(NOW + timedelta(minutes=15))
    polling.run_cycle(NOW + timedelta(minutes=30))
    assert len(env.reviews) == 1
    assert _queue(env) == [(1, "aaaa", "encerrada"), (2, "bbbb", "ignorada")]
    with env.factory() as s:
        assert s.query(m.SystemWarningModel).count() == 1  # PR 1's analysis was still waiting for a human


def test_a_repository_that_fails_to_list_is_logged_and_concludes_nothing(env):
    env.azure.prs = [_pr(1, TEAM[0], "a" * 40, push="2026-10-24T11:58:00Z")]
    polling.run_cycle(NOW)
    env.azure.list_error = RuntimeError("503")
    result = polling.run_cycle(NOW + timedelta(minutes=1))  # still settling, so it stays queued
    assert any("503" in e for e in result.erros)
    assert _queue(env) == [(1, "aaaa", "pendente")]  # not dropped for an outage


# --- 10-15. Reviews never decide; the polling never writes to the PR ------------------------

def test_a_polled_review_always_waits_for_a_human_and_writes_nothing_on_the_pr(env):
    env.azure.prs = [_pr(1, TEAM[0], "a" * 40)]
    polling.run_cycle(NOW)
    with env.factory() as s:
        demand = s.query(m.DemandModel).one()
    assert demand.status == "needs_human_review"
    assert demand.external_reference_key == f"azure_devops:pr:repo-guid:1@{'a' * 40}"
    assert demand.external_reference["work_item_ids"] == [456]
    # FakeAzure raises on any write: no comment, status, vote or completion came from polling.
    assert set(env.azure.calls) <= {"list", "push_date", "get_pr"}


# --- 16. No webhook ----------------------------------------------------------------------------

def test_polling_depends_on_no_webhook():
    source = Path(polling.__file__).read_text(encoding="utf-8")
    imported = {
        node.module for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ImportFrom) and node.module
    }
    assert not any("webhook" in name for name in imported)
    routes = Path(polling.__file__).parents[1] / "interface" / "api" / "routes_webhooks.py"
    # Only the pre-existing "created" event is handled there; E6 added nothing to it.
    assert "git.pullrequest.updated" not in routes.read_text(encoding="utf-8")


# --- 17. Tests never reach the production database --------------------------------------------

def test_the_real_database_is_refused_in_tests():
    with pytest.raises(RuntimeError, match="banco real"):
        base.SessionLocal()
    with pytest.raises(RuntimeError, match="banco real"):
        repository_provider.SessionLocal()
