"""add atcoder handles and multi-platform problem/submission columns

Revision ID: 20261230_add_atcoder_support
Revises: 20260824_optimize_indexes
Create Date: 2026-12-30 11:25:00.000000

"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "20261230_add_atcoder_support"
down_revision = "20260824_optimize_indexes"
branch_labels = None
depends_on = None


def upgrade():
    # 1. Create atcoder_handles table
    op.create_table(
        "atcoder_handles",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("handle", sa.String(length=100), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=True),
        sa.Column("max_rating", sa.Integer(), nullable=True),
        sa.Column("rank", sa.String(length=50), nullable=True),
        sa.Column("max_rank", sa.String(length=50), nullable=True),
        sa.Column("rating_history", sa.JSON(), nullable=True),
        sa.Column(
            "sync_status",
            sa.String(length=20),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_submission_epoch", sa.BigInteger(), nullable=True),
        sa.Column("sync_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_atcoder_handles_user_id", "atcoder_handles", ["user_id"], unique=True)
    op.create_index("ix_atcoder_handles_handle", "atcoder_handles", ["handle"], unique=False)

    # 2. Add contest_code to problems
    with op.batch_alter_table("problems") as batch_op:
        batch_op.add_column(sa.Column("contest_code", sa.String(length=64), nullable=True))
        batch_op.create_index("ix_problems_contest_code", ["contest_code"], unique=False)

    # 3. Extend submissions for multi-platform support
    with op.batch_alter_table("submissions") as batch_op:
        batch_op.add_column(
            sa.Column(
                "platform",
                sa.String(length=32),
                server_default="codeforces",
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column("external_submission_id", sa.String(length=100), nullable=True)
        )
        batch_op.add_column(sa.Column("contest_code", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("platform_problem_id", sa.String(length=100), nullable=True))
        batch_op.alter_column("cf_submission_id", existing_type=sa.BigInteger(), nullable=True)

    op.create_index("ix_submissions_platform", "submissions", ["platform"], unique=False)
    op.create_index(
        "ix_submissions_platform_problem_id",
        "submissions",
        ["platform_problem_id"],
        unique=False,
    )
    op.create_index(
        "ix_submissions_user_platform",
        "submissions",
        ["user_id", "platform"],
        unique=False,
    )
    op.create_index(
        "uq_submissions_platform_ext_id",
        "submissions",
        ["platform", "external_submission_id"],
        unique=True,
    )


def downgrade():
    op.drop_index("uq_submissions_platform_ext_id", table_name="submissions")
    op.drop_index("ix_submissions_user_platform", table_name="submissions")
    op.drop_index("ix_submissions_platform_problem_id", table_name="submissions")
    op.drop_index("ix_submissions_platform", table_name="submissions")

    with op.batch_alter_table("submissions") as batch_op:
        batch_op.alter_column("cf_submission_id", existing_type=sa.BigInteger(), nullable=False)
        batch_op.drop_column("platform_problem_id")
        batch_op.drop_column("contest_code")
        batch_op.drop_column("external_submission_id")
        batch_op.drop_column("platform")

    with op.batch_alter_table("problems") as batch_op:
        batch_op.drop_index("ix_problems_contest_code")
        batch_op.drop_column("contest_code")

    op.drop_index("ix_atcoder_handles_handle", table_name="atcoder_handles")
    op.drop_index("ix_atcoder_handles_user_id", table_name="atcoder_handles")
    op.drop_table("atcoder_handles")
