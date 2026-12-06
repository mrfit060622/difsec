"""Preview or permanently delete a demand and its database dependents.

Run with the PsyCortex service stopped. Graphiti episodes and external systems are not
removed by this script; deployment history requires an explicit opt-in to delete.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections import defaultdict, deque
from pathlib import Path

from sqlalchemy import Table, delete, select
from sqlalchemy.orm import Session

from psycortex.config import get_settings
from psycortex.infrastructure.db.base import Base, SessionLocal
from psycortex.infrastructure.db import models as m


def collect_deletion_plan(
    session: Session, metadata, root_table: Table, root_id: int
) -> tuple[dict[Table, set[int]], list[Table]]:
    primary_key = list(root_table.primary_key.columns)
    if len(primary_key) != 1:
        raise RuntimeError(f"Tabela {root_table.fullname} não tem chave primária simples.")

    rows_by_table: dict[Table, set[int]] = defaultdict(set)
    pending = deque([(root_table, root_id)])
    while pending:
        parent_table, parent_id = pending.popleft()
        if parent_id in rows_by_table[parent_table]:
            continue
        rows_by_table[parent_table].add(parent_id)

        for child_table in metadata.tables.values():
            child_primary_key = list(child_table.primary_key.columns)
            if len(child_primary_key) != 1:
                if any(fk.column.table is parent_table for fk in child_table.foreign_keys):
                    raise RuntimeError(f"Tabela dependente {child_table.fullname} tem chave primária composta.")
                continue
            for foreign_key in child_table.foreign_keys:
                if foreign_key.column.table is not parent_table:
                    continue
                child_ids = session.execute(
                    select(child_primary_key[0]).where(foreign_key.parent == parent_id)
                ).scalars()
                pending.extend((child_table, child_id) for child_id in child_ids)

    dependencies: dict[Table, set[Table]] = {}
    for parent_table in rows_by_table:
        dependencies[parent_table] = {
            child_table
            for child_table in rows_by_table
            if child_table is not parent_table
            and any(foreign_key.column.table is parent_table for foreign_key in child_table.foreign_keys)
        }

    ordered_tables: list[Table] = []
    while dependencies:
        ready = sorted(
            (table for table, parents in dependencies.items() if not parents),
            key=lambda table: table.fullname,
        )
        if not ready:
            cycle = ", ".join(sorted(table.fullname for table in dependencies))
            raise RuntimeError(f"Ciclo entre tabelas dependentes não suportado: {cycle}")
        ready_set = set(ready)
        ordered_tables.extend(ready)
        for table in ready:
            dependencies.pop(table)
        for parents in dependencies.values():
            parents.difference_update(ready_set)

    return dict(rows_by_table), ordered_tables


def delete_planned_rows(session: Session, rows_by_table: dict[Table, set[int]], ordered_tables: list[Table]) -> dict[str, int]:
    deleted: dict[str, int] = {}
    for table in ordered_tables:
        ids = sorted(rows_by_table[table])
        primary_key = list(table.primary_key.columns)[0]
        count = 0
        for offset in range(0, len(ids), 500):
            result = session.execute(delete(table).where(primary_key.in_(ids[offset:offset + 500])))
            count += result.rowcount or 0
        deleted[table.fullname] = count
    return deleted


def artifact_directories(session: Session, demand_ids: set[int]) -> list[tuple[str, int]]:
    if not demand_ids:
        return []
    rows = session.execute(
        select(m.ProjectModel.slug, m.DemandModel.id)
        .join(m.DemandModel, m.DemandModel.project_id == m.ProjectModel.id)
        .where(m.DemandModel.id.in_(demand_ids))
    ).all()
    return [(slug, demand_id) for slug, demand_id in rows]


def remove_artifact_directories(directories: list[tuple[str, int]]) -> None:
    root = get_settings().demand_artifacts_root.resolve()
    for project_slug, demand_id in directories:
        path = root / project_slug / str(demand_id)
        if not path.exists() and not path.is_symlink():
            continue
        if not path.resolve().is_relative_to(root):
            print(f"AVISO: pasta fora da raiz configurada; mantida: {path}", file=sys.stderr)
            continue
        try:
            if path.is_symlink():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path)
        except OSError as exc:
            print(f"AVISO: não foi possível remover {path}: {exc}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("demand_id", type=int, help="ID da demanda a excluir")
    parser.add_argument("--execute", action="store_true", help="Executa a exclusão; sem esta opção só mostra a prévia")
    parser.add_argument("--include-corrections", action="store_true", help="Também exclui demandas de correção ligadas à demanda")
    parser.add_argument("--include-deployments", action="store_true", help="Também exclui o histórico de deploys; não reverte alterações implantadas")
    args = parser.parse_args()

    try:
        with SessionLocal() as session:
            demand = session.get(m.DemandModel, args.demand_id)
            if demand is None:
                print(f"Demanda #{args.demand_id} não encontrada.", file=sys.stderr)
                return 1
            title, status = demand.title, demand.status
            rows_by_table, ordered_tables = collect_deletion_plan(
                session, Base.metadata, m.DemandModel.__table__, args.demand_id
            )
            demand_ids = rows_by_table[m.DemandModel.__table__]
            directories = artifact_directories(session, demand_ids)

        print(f"Demanda #{args.demand_id}: {title}")
        print(f"Status: {status}")
        print("Registros que serão removidos:")
        for table in sorted(rows_by_table, key=lambda item: item.fullname):
            print(f"  {table.fullname}: {len(rows_by_table[table])}")
        existing_dirs = sum(
            (get_settings().demand_artifacts_root / slug / str(demand_id)).exists()
            for slug, demand_id in directories
        )
        print(f"Pastas de artefatos encontradas: {existing_dirs}")

        correction_ids = demand_ids - {args.demand_id}
        deployment_count = len(rows_by_table.get(m.DeploymentRunModel.__table__, set()))
        if not args.execute:
            print("Prévia apenas; nada foi alterado. Use --execute para continuar.")
            return 0
        if status == "running":
            print("Exclusão cancelada: a demanda está em execução. Pare o processamento antes.", file=sys.stderr)
            return 1
        if correction_ids and not args.include_corrections:
            print("Há demandas de correção vinculadas. Repita com --include-corrections para incluí-las.", file=sys.stderr)
            return 1
        if deployment_count and not args.include_deployments:
            print("Há registros de deploy. Repita com --include-deployments para apagar o histórico.", file=sys.stderr)
            return 1

        confirmation = input(f"Digite EXCLUIR {args.demand_id} para confirmar: ")
        if confirmation != f"EXCLUIR {args.demand_id}":
            print("Confirmação não corresponde; nada foi alterado.")
            return 1

        with SessionLocal() as session:
            demand = session.get(m.DemandModel, args.demand_id)
            if demand is None:
                print(f"Demanda #{args.demand_id} não encontrada; nada foi alterado.", file=sys.stderr)
                return 1
            if demand.status == "running":
                print("Exclusão cancelada: a demanda está em execução.", file=sys.stderr)
                return 1
            rows_by_table, ordered_tables = collect_deletion_plan(
                session, Base.metadata, m.DemandModel.__table__, args.demand_id
            )
            demand_ids = rows_by_table[m.DemandModel.__table__]
            if demand_ids - {args.demand_id} and not args.include_corrections:
                print("Surgiram demandas de correção vinculadas; nada foi alterado.", file=sys.stderr)
                return 1
            if rows_by_table.get(m.DeploymentRunModel.__table__) and not args.include_deployments:
                print("Surgiram registros de deploy vinculados; nada foi alterado.", file=sys.stderr)
                return 1
            directories = artifact_directories(session, demand_ids)
            deleted = delete_planned_rows(session, rows_by_table, ordered_tables)
            session.commit()

        for table_name, count in sorted(deleted.items()):
            print(f"Removidos {count} registros de {table_name}.")
        remove_artifact_directories(directories)
        print("Exclusão concluída. Episódios do Graphiti e dados em sistemas externos permanecem.")
        return 0
    except Exception as exc:
        print(f"Erro na exclusão: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())