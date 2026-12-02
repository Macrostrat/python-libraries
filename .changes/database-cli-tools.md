---
macrostrat.database: minor
---

- Add `create_database_cli` (`cli` extra): `db` commands (psql, dump, restore, tables, disconnect, copy) for an application's CLI.
- Add `postgres_tool`, `libpq_environment` and `pipe`, running PostgreSQL tools in containers with the connection in `PG*` variables, not argv.
- Pass dump and restore connections as variables, not argv.
- Await the output file's `close` when streaming a dump.
- Pin SQLAlchemy below 2.1, which SQLAlchemy-Utils 0.42 can't import with.
