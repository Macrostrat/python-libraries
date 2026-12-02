---
macrostrat.database: minor
---

- Add `create_database_cli` (`cli` extra): `db` commands (psql, dump, restore, tables, disconnect, copy) for an application's CLI.
- Add `postgres_tool`, `libpq_environment` and `pipe`, running PostgreSQL tools in containers with the connection in `PG*` variables, not argv.
- Pass dump and restore connections as variables, not argv.
- Await the output file's `close` when streaming a dump.
- Pin SQLAlchemy below 2.1, which SQLAlchemy-Utils 0.42 can't import with.
- `create_database`, `drop_database` and `database_exists` connect over psycopg 3 when given a bare `postgresql://` URL, instead of falling back to psycopg2.
- `run_sql` reports and skips a `NotSupportedError` (such as altering a column a view depends on) like other statement errors, unless `raise_errors` is set.
- Summarize `REVOKE`, `REASSIGN`, `COMMENT`, `TRUNCATE`, `REFRESH` and other less common statements as SQL.
- Add `Database.url`.
