"""Helpers for row-level security in migrations."""

from alembic import op

FUNCTIONS = """
CREATE OR REPLACE FUNCTION app_workspace_id() RETURNS uuid LANGUAGE sql STABLE AS
$$ SELECT NULLIF(current_setting('app.workspace_id', true), '')::uuid $$;
CREATE OR REPLACE FUNCTION app_user_id() RETURNS uuid LANGUAGE sql STABLE AS
$$ SELECT NULLIF(current_setting('app.user_id', true), '')::uuid $$;
"""


def grant_app_role() -> None:
    op.execute("GRANT USAGE ON SCHEMA public TO vap_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO vap_app")
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO vap_app")
    op.execute("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO vap_app")


def tenant_policy(table: str, column: str = "workspace_id") -> None:
    """Rows visible/writable only inside the current workspace context."""
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON {table} "
        f"USING ({column} = app_workspace_id()) WITH CHECK ({column} = app_workspace_id())"
    )


def drop_tenant_policy(table: str) -> None:
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
    op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
