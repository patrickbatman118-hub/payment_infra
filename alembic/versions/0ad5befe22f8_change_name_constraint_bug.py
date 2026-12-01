"""change name constraint bug

Revision ID: 0ad5befe22f8
Revises: 9c26e6cbaf60
Create Date: 2026-12-01 19:33:15.379803

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '0ad5befe22f8'
down_revision: Union[str, Sequence[str], None] = '9c26e6cbaf60'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Drop the existing constraint first
    op.drop_constraint("chk_api_key_name", "tokens", type_="check")

    # Recreate it with the updated condition
    op.create_check_constraint(
        "chk_api_key_name",
        "tokens",
        "(token_type != 'api_key' or name IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("chk_api_key_name", "tokens", type_="check")
    op.create_check_constraint(
        "chk_api_key_name",
        "tokens",
        "((token_type = 'api_key') = (name IS NOT NULL))",
    )
