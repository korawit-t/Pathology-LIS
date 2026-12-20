"""add failed_channel_names to critical_notification_logs

The channels a critical/malignancy alert was meant to go out on and did not.
Before this column every channel the user picked was saved in
notified_channel_names, whether or not the send worked. Rows already saved
stay NULL: which of their sends failed was never kept.

Revision ID: 9c41e7b05da2
Revises: d6efd91c4879
Create Date: 2026-12-20

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9c41e7b05da2'
down_revision: Union[str, Sequence[str], None] = 'd6efd91c4879'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('critical_notification_logs', sa.Column('failed_channel_names', sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('critical_notification_logs', 'failed_channel_names')
