"""Add project pronunciation dictionaries and project-scoped Voice Lab renders.

Revision ID: 20260724_000051
Revises: 20260724_000050
"""

import sqlalchemy as sa
from alembic import op

revision = "20260724_000051"
down_revision = "20260724_000050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pronunciation_dictionaries",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("updated_by", sa.String(length=200), nullable=False),
        sa.CheckConstraint(
            "revision >= 0",
            name=op.f(
                "ck_pronunciation_dictionaries_pronunciation_dictionary_revision_nonnegative"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_pronunciation_dictionaries_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "project_id",
            name=op.f("pk_pronunciation_dictionaries"),
        ),
    )
    op.create_table(
        "pronunciation_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("phrase", sa.String(length=300), nullable=False),
        sa.Column("normalized_phrase", sa.String(length=300), nullable=False),
        sa.Column("pronunciation", sa.String(length=500), nullable=False),
        sa.Column("alphabet", sa.String(length=20), nullable=False),
        sa.Column("language", sa.String(length=35), nullable=False),
        sa.Column("case_sensitive", sa.Boolean(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("updated_by", sa.String(length=200), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "alphabet IN ('alias', 'ipa', 'arpabet', 'x_sampa')",
            name=op.f("ck_pronunciation_entries_pronunciation_entry_alphabet_valid"),
        ),
        sa.CheckConstraint(
            "revision > 0",
            name=op.f("ck_pronunciation_entries_pronunciation_entry_revision_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["pronunciation_dictionaries.project_id"],
            name=op.f("fk_pronunciation_entries_project_id_pronunciation_dictionaries"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pronunciation_entries")),
        sa.UniqueConstraint(
            "project_id",
            "language",
            "normalized_phrase",
            "alphabet",
            "case_sensitive",
            name="uq_pronunciation_entry_scope",
        ),
    )
    op.create_index(
        op.f("ix_pronunciation_entries_project_id"),
        "pronunciation_entries",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_pronunciation_entries_active"),
        "pronunciation_entries",
        ["active"],
        unique=False,
    )
    op.add_column(
        "voice_lab_renders",
        sa.Column("project_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_voice_lab_renders_project_id_projects"),
        "voice_lab_renders",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_voice_lab_renders_project_id"),
        "voice_lab_renders",
        ["project_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_voice_lab_renders_project_id"),
        table_name="voice_lab_renders",
    )
    op.drop_constraint(
        op.f("fk_voice_lab_renders_project_id_projects"),
        "voice_lab_renders",
        type_="foreignkey",
    )
    op.drop_column("voice_lab_renders", "project_id")
    op.drop_index(
        op.f("ix_pronunciation_entries_active"),
        table_name="pronunciation_entries",
    )
    op.drop_index(
        op.f("ix_pronunciation_entries_project_id"),
        table_name="pronunciation_entries",
    )
    op.drop_table("pronunciation_entries")
    op.drop_table("pronunciation_dictionaries")
