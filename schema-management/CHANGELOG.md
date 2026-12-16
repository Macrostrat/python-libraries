# Changelog

## [2.1.2] - 2026-12-16 [_changes_](https://github.com/Macrostrat/python-libraries/compare/macrostrat.schema_management-v2.1.1...macrostrat.schema_management-v2.1.2)

- Planning no longer fails with a `KeyError` on `pg_temp_…` while another session has a temporary table with a constraint.

## [2.1.1] - 2026-12-15 [_changes_](https://github.com/Macrostrat/python-libraries/compare/macrostrat.schema_management-v2.1.0...macrostrat.schema_management-v2.1.1)

- Require `macrostrat.database` 4.8.1 or newer.

## [2.1.0] - 2026-12-02 [_changes_](https://github.com/Macrostrat/python-libraries/compare/macrostrat.schema_management-v2.0.1...macrostrat.schema_management-v2.1.0)

- Add `AppOwnerMigration`, a base for a migration re-owning to an application's role what another role built.
- Plans ignore grants on extensions' tables.
- Retry a GRANT or REVOKE that the applying role could run but not apply as the connector, instead of letting it silently change nothing.
- Require `macrostrat.database` 4.8.0 or newer.

## [2.0.1] - 2026-11-22 [_changes_](https://github.com/Macrostrat/python-libraries/compare/macrostrat.schema_management-v2.0.0...macrostrat.schema_management-v2.0.1)

- Inspect databases for a plan through their own engines, so `connect_args` apply and URL `options` containing spaces connect.

## [2.0.0] - 2026-11-16

- Declarative schema chunks, schema diffs, sync and condition-checked migrations, generalized from Macrostrat's `schema-management` module.
- `SchemaApp` describes an application; `create_schema_cli` builds its `schema` commands.
