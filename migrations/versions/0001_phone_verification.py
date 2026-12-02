from alembic import op
import sqlalchemy as sa

revision = "0001_phone_verification"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mini_users",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("openid", sa.String(128), nullable=False, unique=True),
        sa.Column("phone_hash", sa.String(64)),
        sa.Column("auth_status", sa.String(32), nullable=False, server_default="unverified"),
        sa.Column("member_contact_id", sa.String(128)),
        sa.Column("enterprise_id", sa.String(128)),
        sa.Column("enterprise_role", sa.String(32)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_mini_users_openid", "mini_users", ["openid"])
    op.create_table(
        "staff_review_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("openid", sa.String(128), nullable=False),
        sa.Column("member_contact_id", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
    )


def downgrade():
    op.drop_table("staff_review_events")
    op.drop_index("ix_mini_users_openid", table_name="mini_users")
    op.drop_table("mini_users")
