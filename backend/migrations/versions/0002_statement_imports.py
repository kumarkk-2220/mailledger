"""statement imports (manual PDF/CSV/Excel statements) + transaction origin fields

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-09
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

JSONB = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "statement_imports",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("file_type", sa.String(length=10), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("was_encrypted", sa.Boolean(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("engine", sa.String(length=20), nullable=True),
        sa.Column("statement_kind", sa.String(length=20), nullable=False),
        sa.Column("bank_name", sa.String(length=120), nullable=True),
        sa.Column("last4", sa.String(length=8), nullable=True),
        sa.Column("instrument_id", sa.Integer(), nullable=True),
        sa.Column("holder_name", sa.String(length=200), nullable=True),
        sa.Column("holder_matches", sa.Boolean(), nullable=True),
        sa.Column("period_start", sa.Date(), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("balance_checked", sa.Integer(), nullable=False),
        sa.Column("balance_ok", sa.Integer(), nullable=False),
        sa.Column("counts", JSONB, nullable=False),
        sa.Column("warnings", JSONB, nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["instrument_id"], ["instruments.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_statement_imports_user_id"), "statement_imports", ["user_id"], unique=False)
    op.create_index("ix_statement_imports_user_sha", "statement_imports", ["user_id", "file_sha256"], unique=False)

    op.add_column("transactions", sa.Column("origin", sa.String(length=20), server_default="email", nullable=False))
    op.add_column("transactions", sa.Column("time_known", sa.Boolean(), server_default="true", nullable=False))
    op.add_column("transactions",
                  sa.Column("statement_verified", sa.Boolean(), server_default="false", nullable=False))
    op.add_column("transactions", sa.Column("statement_import_id", sa.Integer(), nullable=True))
    op.create_index(op.f("ix_transactions_statement_import_id"), "transactions", ["statement_import_id"], unique=False)
    op.create_foreign_key("transactions_statement_import_id_fkey", "transactions", "statement_imports",
                          ["statement_import_id"], ["id"], ondelete="SET NULL")

    op.create_table(
        "statement_rows",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("import_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("row_index", sa.Integer(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("txn_date", sa.Date(), nullable=False),
        sa.Column("value_date", sa.Date(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("reference_no", sa.String(length=64), nullable=True),
        sa.Column("direction", sa.String(length=10), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("balance", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("instrument_type", sa.String(length=20), nullable=False),
        sa.Column("card_last4", sa.String(length=8), nullable=True),
        sa.Column("merchant_raw", sa.String(length=255), nullable=True),
        sa.Column("upi_vpa", sa.String(length=255), nullable=True),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("issues", JSONB, nullable=False),
        sa.Column("include", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("match_transaction_id", sa.Integer(), nullable=True),
        sa.Column("match_reason", sa.String(length=120), nullable=True),
        sa.Column("action", sa.String(length=20), nullable=True),
        sa.Column("transaction_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["import_id"], ["statement_imports.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["match_transaction_id"], ["transactions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["transaction_id"], ["transactions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_statement_rows_import_id"), "statement_rows", ["import_id"], unique=False)
    op.create_index(op.f("ix_statement_rows_transaction_id"), "statement_rows", ["transaction_id"], unique=False)
    op.create_index("ix_statement_rows_user_fp", "statement_rows", ["user_id", "fingerprint"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_statement_rows_user_fp", table_name="statement_rows")
    op.drop_index(op.f("ix_statement_rows_transaction_id"), table_name="statement_rows")
    op.drop_index(op.f("ix_statement_rows_import_id"), table_name="statement_rows")
    op.drop_table("statement_rows")
    op.drop_constraint("transactions_statement_import_id_fkey", "transactions", type_="foreignkey")
    op.drop_index(op.f("ix_transactions_statement_import_id"), table_name="transactions")
    op.drop_column("transactions", "statement_import_id")
    op.drop_column("transactions", "statement_verified")
    op.drop_column("transactions", "time_known")
    op.drop_column("transactions", "origin")
    op.drop_index("ix_statement_imports_user_sha", table_name="statement_imports")
    op.drop_index(op.f("ix_statement_imports_user_id"), table_name="statement_imports")
    op.drop_table("statement_imports")
