"""Remember the interpretation of original CSV uploads.

Revision ID: 20261202_0022
Revises: 20261111_0021
"""
from alembic import op
import sqlalchemy as sa

revision = "20261202_0022"
down_revision = "20261111_0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("datasets", sa.Column("csv_options", sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    op.drop_column("datasets", "csv_options")
