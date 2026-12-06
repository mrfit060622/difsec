from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from psycortex.infrastructure.db.base import Base
from psycortex.infrastructure.db.models import (
    DemandModel,
    PipelineRunModel,
    PipelineStageModel,
    ProjectModel,
    SpecialistExecutionModel,
)
from scripts.delete_demand import collect_deletion_plan, delete_planned_rows


def test_delete_plan_removes_pipeline_dependents_with_foreign_keys_enabled():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        project = ProjectModel(slug="test", name="Test")
        session.add(project)
        session.flush()
        demand = DemandModel(project_id=project.id, title="Delete test", description="")
        session.add(demand)
        session.flush()
        run = PipelineRunModel(demand_id=demand.id)
        session.add(run)
        session.flush()
        stage = PipelineStageModel(pipeline_run_id=run.id, stage_type="test")
        session.add(stage)
        session.flush()
        execution = SpecialistExecutionModel(
            pipeline_stage_id=stage.id,
            specialist_key_snapshot="test",
            prompt_sent="",
            raw_output="",
            model_used="test",
        )
        session.add(execution)
        session.flush()
        demand_id = demand.id
        run_id = run.id
        stage_id = stage.id
        execution_id = execution.id

        rows_by_table, ordered_tables = collect_deletion_plan(
            session, Base.metadata, DemandModel.__table__, demand_id
        )
        deleted = delete_planned_rows(session, rows_by_table, ordered_tables)
        session.commit()

        assert session.get(DemandModel, demand_id) is None
        assert session.get(PipelineRunModel, run_id) is None
        assert session.get(PipelineStageModel, stage_id) is None
        assert session.get(SpecialistExecutionModel, execution_id) is None
        assert deleted["demandas"] == 1
        assert deleted["execucoes_especialistas"] == 1