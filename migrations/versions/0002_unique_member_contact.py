from alembic import op
import sqlalchemy as sa

revision = "0002_unique_member_contact"
down_revision = "0001_phone_verification"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint(
        "uq_mini_users_member_contact_id", "mini_users", ["member_contact_id"]
    )


def downgrade():
    op.drop_constraint(
        "uq_mini_users_member_contact_id", "mini_users", type_="unique"
    )
