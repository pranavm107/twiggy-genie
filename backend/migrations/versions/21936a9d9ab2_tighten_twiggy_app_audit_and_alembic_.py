"""tighten twiggy_app audit and alembic privileges

Revision ID: 21936a9d9ab2
Revises: 925ba9a87b14
Create Date: 2026-12-24 23:51:12.320336

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '21936a9d9ab2'
down_revision: Union[str, Sequence[str], None] = '925ba9a87b14'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "REVOKE UPDATE, DELETE, TRUNCATE ON TABLE alembic_version, security_audit_events FROM twiggy_app;"
    )


def downgrade() -> None:
    op.execute(
        "GRANT UPDATE, DELETE ON TABLE alembic_version, security_audit_events TO twiggy_app;"
    )
