"""Re-owning another role's objects, and leaving extensions' objects alone.

A database restored as a cluster's superuser keeps that role's objects; the
app-owner migration converges it. An extension's tables belong to the extension,
so neither the migration nor a plan's grants should touch them.
"""

from pytest import fixture, skip
from sqlalchemy.engine import make_url

from macrostrat.database import Database
from macrostrat.database.utils import temporary_database
from macrostrat.schema_management import (
    ApplicationStatus,
    AppOwnerMigration,
    concrete_migrations,
)
from macrostrat.schema_management.migrations import reassignments
from macrostrat.schema_management.plan.inspect import PRIVILEGES_QUERY

_OWNER = "app_owner_test_owner"
_GRANTEE = "app_owner_test_grantee"


@fixture
def db(database_url):
    url = make_url(str(database_url)).set(database="app_owner")
    with temporary_database(url, force_drop=True) as engine:
        db = Database(engine)
        available = db.run_query(
            "SELECT 1 FROM pg_available_extensions WHERE name = 'postgis'"
        ).scalar()
        if not available:
            skip("needs PostGIS, whose spatial_ref_sys is an extension's table")
        db.run_sql(
            f"""
            DROP ROLE IF EXISTS {_OWNER};
            DROP ROLE IF EXISTS {_GRANTEE};
            CREATE ROLE {_OWNER};
            CREATE ROLE {_GRANTEE};
            CREATE EXTENSION postgis;
            CREATE TABLE public.users (id serial PRIMARY KEY);
            CREATE TABLE public.other (id int);
            CREATE SCHEMA app;
            CREATE TYPE app.kind AS ENUM ('a', 'b');
            CREATE TABLE app.notes (id serial PRIMARY KEY, kind app.kind);
            CREATE VIEW app.recent AS SELECT * FROM app.notes;
            CREATE FUNCTION app.one() RETURNS int LANGUAGE sql AS 'SELECT 1';
            """,
            raise_errors=True,
        )
        try:
            yield db
        finally:
            db.run_sql(f"DROP OWNED BY {_OWNER}, {_GRANTEE}", raise_errors=True)
            db.engine.dispose()
    Database(database_url).run_sql(
        f"DROP ROLE IF EXISTS {_OWNER}; DROP ROLE IF EXISTS {_GRANTEE}",
        raise_errors=True,
    )


def test_reassignments_skip_extension_members_and_owned_sequences(db):
    statements = reassignments(db, _OWNER)
    assert "ALTER TABLE app.notes OWNER TO app_owner_test_owner" in statements
    assert "ALTER TABLE app.recent OWNER TO app_owner_test_owner" in statements
    assert "ALTER TYPE app.kind OWNER TO app_owner_test_owner" in statements
    assert "ALTER ROUTINE app.one() OWNER TO app_owner_test_owner" in statements
    assert statements[-1].startswith("ALTER SCHEMA")
    joined = "\n".join(statements)
    # A serial's sequence follows its table.
    assert "notes_id_seq" not in joined
    assert "spatial_ref_sys" not in joined
    routines = [s for s in statements if s.startswith("ALTER ROUTINE")]
    assert routines == ["ALTER ROUTINE app.one() OWNER TO app_owner_test_owner"]


def test_excluded_schemas_keep_their_owners_apart_from_included_objects(db):
    statements = reassignments(
        db, _OWNER, excluded_schemas=["public"], included_objects=["public.users"]
    )
    joined = "\n".join(statements)
    assert "ALTER TABLE public.users OWNER" in joined
    assert "public.other" not in joined
    assert "ALTER SCHEMA public" not in joined


class _Owner(AppOwnerMigration):
    name = "app-owner"
    subsystem = "test"
    app_owner = _OWNER
    excluded_schemas = ("public",)
    included_objects = ("public.users",)
    provision_hint = "create it first"


class _Missing(AppOwnerMigration):
    name = "missing-owner"
    subsystem = "test"
    app_owner = "no_such_role"


def test_the_migration_converges(db):
    found = concrete_migrations()
    assert _Owner in found and AppOwnerMigration not in found
    instance = _Owner()
    assert instance.owner is None
    assert instance.description == f"Make {_OWNER} the owner of what another role built"
    assert instance.should_apply(db) == ApplicationStatus.CAN_APPLY
    instance.apply(db)
    assert instance.should_apply(db) == ApplicationStatus.APPLIED
    owner = db.run_query(
        "SELECT pg_get_userbyid(relowner) FROM pg_class"
        " WHERE oid = 'app.notes_id_seq'::regclass"
    ).scalar()
    assert owner == _OWNER  # moved with its table
    assert instance.explain(db) == [f"no {_OWNER} role: create it first"]

    missing = _Missing()
    assert missing.should_apply(db) == ApplicationStatus.CANT_APPLY
    assert missing.explain(db) == ["no no_such_role role"]


def test_plans_ignore_grants_on_extension_tables(db):
    db.run_sql(
        f"GRANT SELECT ON public.spatial_ref_sys, app.notes TO {_GRANTEE}",
        raise_errors=True,
    )
    rows = db.run_query(PRIVILEGES_QUERY).fetchall()
    granted = {(r.schema, r.name) for r in rows if r.user == _GRANTEE}
    assert granted == {("app", "notes")}
