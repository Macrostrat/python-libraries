"""A GRANT or REVOKE the applying role can't carry out is retried as the connector.

Postgres only warns when a role that isn't the grantor revokes or grants, so
without this the statement changes nothing and the next plan proposes it again.
"""

from pytest import fixture, mark
from sqlalchemy.engine import make_url

from macrostrat.database import Database
from macrostrat.database.utils import temporary_database
from macrostrat.schema_management.database.roles import applied_as_owner

_OWNER = "privilege_warnings_owner"
_GRANTEE = "privilege_warnings_grantee"


@fixture
def db(database_url):
    url = make_url(str(database_url)).set(database="privilege_warnings")
    with temporary_database(url, force_drop=True) as engine:
        db = Database(engine)
        db.run_sql(
            f"""
            DROP ROLE IF EXISTS {_OWNER};
            DROP ROLE IF EXISTS {_GRANTEE};
            CREATE ROLE {_OWNER};
            CREATE ROLE {_GRANTEE};
            CREATE TABLE public.t (id int);
            GRANT SELECT ON public.t TO {_OWNER}, {_GRANTEE};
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


def _privileges(db) -> set[str]:
    rows = db.run_query(
        "SELECT privilege_type FROM information_schema.role_table_grants"
        " WHERE table_name = 't' AND grantee = :grantee",
        dict(grantee=_GRANTEE),
    )
    return {r.privilege_type for r in rows}


@mark.parametrize(
    "statement, expected",
    [
        (f"REVOKE SELECT ON public.t FROM {_GRANTEE}", set()),
        (f"GRANT INSERT ON public.t TO {_GRANTEE}", {"SELECT", "INSERT"}),
    ],
)
def test_unapplied_privilege_change_is_retried_as_connector(db, statement, expected):
    with applied_as_owner(db, _OWNER) as escalate:
        db.run_sql(statement, on_error=escalate, raise_errors=True)
    assert _privileges(db) == expected
