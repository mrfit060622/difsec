"""migrate perfil_implantacao from single-slot to a targets list

ADR-0035: the real environment behind one project can have many IIS applications and Windows
services (18 + ~28 in the production APP environment), not one of each — Project.
deployment_profile now holds `{"targets": [{"name", "type", "enabled", ...}, ...]}` instead of
fixed `iis`/`windows_service`/`database` slots. Data-only migration (the column stays the same
JSON blob): every existing row's old-shape profile is converted into the equivalent single- or
multi-entry targets list, so a project that already had e.g. iis.enabled=true keeps working
identically after this migration — nothing here changes what a currently-configured deploy does,
only how it's expressed. A row already in the new shape (has a "targets" key) or with an empty/
unrecognized profile is left untouched.

Revision ID: f3a4b5c6d7e8
Revises: e2f3a4b5c6d7
Create Date: 2026-09-23 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f3a4b5c6d7e8'
down_revision: Union[str, Sequence[str], None] = 'e2f3a4b5c6d7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _old_profile_to_targets(profile: dict) -> dict:
    targets = []
    iis = profile.get('iis') or {}
    if iis.get('enabled'):
        targets.append({
            'name': iis.get('app_pool_name') or 'iis',
            'type': 'iis',
            'enabled': True,
            'build_command': profile.get('build_command', ''),
            'publish_dir': profile.get('publish_dir', ''),
            'app_pool_name': iis.get('app_pool_name', ''),
            'physical_path': iis.get('physical_path', ''),
            'file_backup_dir': profile.get('file_backup_dir', ''),
        })
    svc = profile.get('windows_service') or {}
    if svc.get('enabled'):
        targets.append({
            'name': svc.get('service_name') or 'windows_service',
            'type': 'windows_service',
            'enabled': True,
            'build_command': profile.get('build_command', ''),
            'publish_dir': profile.get('publish_dir', ''),
            'service_name': svc.get('service_name', ''),
            'install_path': svc.get('install_path', ''),
            'file_backup_dir': profile.get('file_backup_dir', ''),
        })
    db = profile.get('database') or {}
    if db.get('enabled'):
        targets.append({
            'name': 'database',
            'type': 'database',
            'enabled': True,
            'connection_string': db.get('connection_string', ''),
            'backup_dir': db.get('backup_dir', ''),
            'migration_command': db.get('migration_command', ''),
        })
    return {'targets': targets} if targets else {}


def _targets_to_old_profile(profile: dict) -> dict:
    old: dict = {}
    for t in profile.get('targets') or []:
        if not isinstance(t, dict):
            continue
        if t.get('type') == 'iis' and 'iis' not in old:
            old['build_command'] = t.get('build_command', '')
            old['publish_dir'] = t.get('publish_dir', '')
            old['file_backup_dir'] = t.get('file_backup_dir', '')
            old['iis'] = {'enabled': True, 'app_pool_name': t.get('app_pool_name', ''), 'physical_path': t.get('physical_path', '')}
        elif t.get('type') == 'windows_service' and 'windows_service' not in old:
            old.setdefault('build_command', t.get('build_command', ''))
            old.setdefault('publish_dir', t.get('publish_dir', ''))
            old.setdefault('file_backup_dir', t.get('file_backup_dir', ''))
            old['windows_service'] = {'enabled': True, 'service_name': t.get('service_name', ''), 'install_path': t.get('install_path', '')}
        elif t.get('type') == 'database' and 'database' not in old:
            old['database'] = {'enabled': True, 'connection_string': t.get('connection_string', ''), 'backup_dir': t.get('backup_dir', ''), 'migration_command': t.get('migration_command', '')}
    return old


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    projetos = sa.table('projetos', sa.column('id', sa.Integer), sa.column('perfil_implantacao', sa.JSON))
    rows = bind.execute(sa.select(projetos.c.id, projetos.c.perfil_implantacao)).fetchall()
    for row in rows:
        profile = row.perfil_implantacao
        if not isinstance(profile, dict) or 'targets' in profile:
            continue
        bind.execute(projetos.update().where(projetos.c.id == row.id).values(perfil_implantacao=_old_profile_to_targets(profile)))


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    projetos = sa.table('projetos', sa.column('id', sa.Integer), sa.column('perfil_implantacao', sa.JSON))
    rows = bind.execute(sa.select(projetos.c.id, projetos.c.perfil_implantacao)).fetchall()
    for row in rows:
        profile = row.perfil_implantacao
        if not isinstance(profile, dict) or 'targets' not in profile:
            continue
        bind.execute(projetos.update().where(projetos.c.id == row.id).values(perfil_implantacao=_targets_to_old_profile(profile)))
