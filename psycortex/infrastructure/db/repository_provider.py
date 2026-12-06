"""SqlRepositoryProvider: the only implementation of domain.ports.RepositoryProvider (ADR-0006,
Fases 3-8). Replicates session_scope()'s exact commit/rollback/close semantics behind a context
manager that exposes one property per repository, instead of every call site opening its own
session and constructing Sql*Repository classes inline.
"""

from __future__ import annotations

from psycortex.infrastructure.db.base import SessionLocal
from psycortex.infrastructure.db.difsec_repository import SqlDifSecRepository
from psycortex.infrastructure.db.rule_catalog_repository import SqlRuleCatalogRepository
from psycortex.infrastructure.db.repositories import (
    SqlAuditRepository,
    SqlCodeAccessLogRepository,
    SqlDecisionLedgerQueryRepository,
    SqlDemandFileArtifactRepository,
    SqlDemandRepository,
    SqlDeploymentRepository,
    SqlDocumentRepository,
    SqlEvolutionRepository,
    SqlKnowledgeRepository,
    SqlMentorRepository,
    SqlMentorReviewRepository,
    SqlPipelineRepository,
    SqlPlaybookSnapshotRepository,
    SqlProjectRepository,
    SqlSecretScanRepository,
    SqlSystemWarningRepository,
)


class SqlRepositoryProvider:
    """One instance per unit of work — construct fresh inside a `with` block (never cached),
    the same reason a raw Session can't be an lru_cache singleton either."""

    def __init__(self) -> None:
        self._session = None

    def __enter__(self) -> "SqlRepositoryProvider":
        self._session = SessionLocal()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        session = self._session
        try:
            if exc_type is None:
                session.commit()
            else:
                session.rollback()
        finally:
            session.close()
            self._session = None

    @property
    def projects(self) -> SqlProjectRepository:
        return SqlProjectRepository(self._session)

    @property
    def demands(self) -> SqlDemandRepository:
        return SqlDemandRepository(self._session)

    @property
    def pipelines(self) -> SqlPipelineRepository:
        return SqlPipelineRepository(self._session)

    @property
    def knowledge(self) -> SqlKnowledgeRepository:
        return SqlKnowledgeRepository(self._session)

    @property
    def mentor(self) -> SqlMentorRepository:
        return SqlMentorRepository(self._session)

    @property
    def documents(self) -> SqlDocumentRepository:
        return SqlDocumentRepository(self._session)

    @property
    def playbook_snapshots(self) -> SqlPlaybookSnapshotRepository:
        return SqlPlaybookSnapshotRepository(self._session)

    @property
    def audits(self) -> SqlAuditRepository:
        return SqlAuditRepository(self._session)

    @property
    def secret_scans(self) -> SqlSecretScanRepository:
        return SqlSecretScanRepository(self._session)

    @property
    def evolution(self) -> SqlEvolutionRepository:
        return SqlEvolutionRepository(self._session)

    @property
    def mentor_reviews(self) -> SqlMentorReviewRepository:
        return SqlMentorReviewRepository(self._session)

    @property
    def decision_ledger(self) -> SqlDecisionLedgerQueryRepository:
        return SqlDecisionLedgerQueryRepository(self._session)

    @property
    def deployments(self) -> SqlDeploymentRepository:
        return SqlDeploymentRepository(self._session)

    @property
    def code_access_log(self) -> SqlCodeAccessLogRepository:
        return SqlCodeAccessLogRepository(self._session)

    @property
    def system_warnings(self) -> SqlSystemWarningRepository:
        return SqlSystemWarningRepository(self._session)

    @property
    def demand_file_artifacts(self) -> SqlDemandFileArtifactRepository:
        return SqlDemandFileArtifactRepository(self._session)

    @property
    def difsec(self) -> SqlDifSecRepository:
        return SqlDifSecRepository(self._session)

    @property
    def catalog(self) -> SqlRuleCatalogRepository:
        return SqlRuleCatalogRepository(self._session)

    def commit(self) -> None:
        self._session.commit()

    def rollback(self) -> None:
        self._session.rollback()
