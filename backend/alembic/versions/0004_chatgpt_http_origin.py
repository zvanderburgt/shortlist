"""Remember one optional LAN origin for manual ChatGPT returns per user."""

import sqlalchemy as sa
from alembic import op

revision = "0004_chatgpt_http_origin"
down_revision = "0003_provider_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("chatgpt_http_origin", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "chatgpt_http_origin")
