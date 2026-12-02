"""Make an application's role the owner of what another role built.

A declarative build is applied as the owning role, but a plan is ownership-blind,
so a database built or restored as another role (a cluster's superuser) keeps
that role's objects. The migration this makes converges it with one
``ALTER … OWNER TO`` per object. Extension members are left alone.
"""

from typing import Iterable, Optional

from macrostrat.database import Database

from .migration import ApplicationStatus, Migration

DEFAULT_EXCLUDED_SCHEMAS = ("information_schema", "topology", "tiger", "tiger_data")

_APP_SCHEMA = "n.nspname <> ALL(:excluded) AND n.nspname NOT LIKE 'pg\\_%'"


def extension_member(catalog: str, oid: str) -> str:
    """SQL: whether the object *oid* in ``pg_catalog.<catalog>`` belongs to an extension."""
    return (
        "EXISTS (SELECT 1 FROM pg_catalog.pg_depend e"
        f" WHERE e.classid = CAST('pg_catalog.{catalog}' AS regclass)"
        f" AND e.objid = {oid} AND e.deptype = 'e')"
    )


def _app_object(name: str) -> str:
    return f"(({_APP_SCHEMA}) OR n.nspname || '.' || {name} = ANY(:included))"


# Foreign servers first, so the owner can rebuild them; schemas last. Sequences
# owned by a column follow their table.
_REASSIGNMENTS = f"""
SELECT statement FROM (
  SELECT 0 AS stage, 'ALTER SERVER ' || quote_ident(s.srvname)
      || ' OWNER TO ' || quote_ident(:owner) AS statement
  FROM pg_catalog.pg_foreign_server s
  WHERE :servers AND pg_catalog.pg_get_userbyid(s.srvowner) <> :owner
  UNION ALL
  SELECT 1, 'ALTER '
      || (CASE c.relkind WHEN 'f' THEN 'FOREIGN TABLE'
                         WHEN 'm' THEN 'MATERIALIZED VIEW'
                         ELSE 'TABLE' END)
      || ' ' || quote_ident(n.nspname) || '.' || quote_ident(c.relname)
      || ' OWNER TO ' || quote_ident(:owner)
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
  WHERE c.relkind IN ('r','p','v','m','S','f') AND {_app_object("c.relname")}
    AND pg_catalog.pg_get_userbyid(c.relowner) <> :owner
    AND NOT {extension_member("pg_class", "c.oid")}
    AND NOT (c.relkind = 'S' AND EXISTS (
      SELECT 1 FROM pg_catalog.pg_depend d
      WHERE d.objid = c.oid AND d.deptype IN ('a','i') AND d.refobjsubid <> 0))
  UNION ALL
  SELECT 2, 'ALTER ' || (CASE WHEN p.prokind = 'a' THEN 'AGGREGATE' ELSE 'ROUTINE' END)
      || ' ' || cast(cast(p.oid AS regprocedure) AS text) || ' OWNER TO ' || quote_ident(:owner)
  FROM pg_catalog.pg_proc p
  JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
  WHERE {_APP_SCHEMA} AND pg_catalog.pg_get_userbyid(p.proowner) <> :owner
    AND NOT {extension_member("pg_proc", "p.oid")}
  UNION ALL
  SELECT 3, 'ALTER TYPE ' || quote_ident(n.nspname) || '.' || quote_ident(t.typname)
      || ' OWNER TO ' || quote_ident(:owner)
  FROM pg_catalog.pg_type t
  JOIN pg_catalog.pg_namespace n ON n.oid = t.typnamespace
  WHERE {_app_object("t.typname")} AND pg_catalog.pg_get_userbyid(t.typowner) <> :owner
    AND NOT {extension_member("pg_type", "t.oid")}
    AND (t.typtype IN ('e','d')
         OR (t.typtype = 'c'
             AND EXISTS (SELECT 1 FROM pg_catalog.pg_class rc
                         WHERE rc.oid = t.typrelid AND rc.relkind = 'c')))
  UNION ALL
  SELECT 4, 'ALTER SCHEMA ' || quote_ident(n.nspname) || ' OWNER TO ' || quote_ident(:owner)
  FROM pg_catalog.pg_namespace n
  WHERE {_APP_SCHEMA} AND pg_catalog.pg_get_userbyid(n.nspowner) <> :owner
    AND NOT {extension_member("pg_namespace", "n.oid")}
) s
ORDER BY stage, statement
"""


def reassignments(
    db: Database,
    owner: str,
    *,
    excluded_schemas: Iterable[str] = DEFAULT_EXCLUDED_SCHEMAS,
    included_objects: Iterable[str] = (),
    include_servers: bool = True,
) -> list[str]:
    """The ``ALTER … OWNER TO`` statements that would make *owner* own the rest."""
    params = dict(
        owner=owner,
        excluded=list(excluded_schemas),
        included=list(included_objects),
        servers=include_servers,
    )
    return [r.statement for r in db.run_query(_REASSIGNMENTS, params)]


def app_owner_migration(
    owner: str,
    *,
    subsystem: str,
    name: str = "app-owner",
    excluded_schemas: Iterable[str] = DEFAULT_EXCLUDED_SCHEMAS,
    included_objects: Iterable[str] = (),
    include_servers: bool = True,
    provision_hint: Optional[str] = None,
    readiness_state: str = "ga",
) -> type[Migration]:
    """A migration re-owning to *owner* what another role holds.

    Schemas in *excluded_schemas* keep their owners, apart from the tables and
    types named in *included_objects* (``"public.users"``). *provision_hint* is
    shown when the role doesn't exist yet. Assign the result at module level in
    the application's migrations package: the runner finds migrations among
    `Migration`'s subclasses, which are only weakly held.
    """
    options = dict(
        excluded_schemas=tuple(excluded_schemas),
        included_objects=tuple(included_objects),
        include_servers=include_servers,
    )

    class AppOwnerMigration(Migration):
        owner = None  # re-owning another role's objects needs the connector
        load_sql_files = False

        def should_apply(self, db: Database) -> ApplicationStatus:
            exists = db.run_query(
                "SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :owner)",
                dict(owner=self.app_owner),
            ).scalar()
            if not exists:
                return ApplicationStatus.CANT_APPLY
            if reassignments(db, self.app_owner, **options):
                return ApplicationStatus.CAN_APPLY
            return ApplicationStatus.APPLIED

        def explain(self, db: Database) -> list[str]:
            hint = f": {provision_hint}" if provision_hint else ""
            return [f"no {self.app_owner} role{hint}"]

        def apply(self, db: Database):
            statements = reassignments(db, self.app_owner, **options)
            db.session.commit()
            print(f"Re-owning {len(statements)} objects to {self.app_owner}")
            for statement in statements:
                db.run_sql(statement, raise_errors=True)

    AppOwnerMigration.name = name
    AppOwnerMigration.description = f"Make {owner} the owner of what another role built"
    AppOwnerMigration.subsystem = subsystem
    AppOwnerMigration.readiness_state = readiness_state
    AppOwnerMigration.app_owner = owner
    return AppOwnerMigration
