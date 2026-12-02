"""A `db` command group: a database through PostgreSQL's own tools.

Needs the ``cli`` extra (Typer). The application supplies the connection and,
optionally, the access checks, so this knows nothing of its configuration:

.. code-block:: python

    db_app = create_database_cli(
        lambda: settings.database_url(),
        authorize=environments.require_access,
        environment=lambda: environments.env,
    )
    app.add_typer(db_app, name="db")
"""

import asyncio
import os
from datetime import date
from pathlib import Path
from sys import stdin, stdout
from typing import Callable, Optional, Union

import typer
from rich import print
from sqlalchemy.engine import make_url
from typer import Argument, Context, Option

from .core import Database
from .transfer.tools import DEFAULT_IMAGE, pipe, postgres_tool
from .utils import create_database, database_exists

# authorize(scope, *, action, assume_yes): scope is "read", "data" or "schema".
Authorize = Callable[..., None]
Setting = Union[str, Callable[[], Optional[str]]]

_PASSTHROUGH = {"allow_extra_args": True, "ignore_unknown_options": True}
# Owners and grants name a cluster's roles, which another cluster may lack.
_ROLE_FREE = ["--no-owner", "--no-privileges"]


def _no_check(scope, *, action=None, assume_yes=False):
    return None


def _value(setting: Setting) -> Optional[str]:
    return setting() if callable(setting) else setting


def _as_user() -> list[str]:
    # Files a tool writes are left owned by the caller, not root.
    if hasattr(os, "getuid"):
        return ["--user", f"{os.getuid()}:{os.getgid()}"]
    return []


def create_database_cli(
    url: Callable[[], Optional[str]],
    *,
    authorize: Authorize = _no_check,
    environment: Callable[[], Optional[str]] = lambda: None,
    other_environment: Optional[Callable[[str, str], str]] = None,
    image: Setting = DEFAULT_IMAGE,
    docker_localhost: Setting = "localhost",
    dump_prefix: str = "database",
    after_restore: Optional[str] = None,
) -> typer.Typer:
    """The `db` commands for the database *url* returns.

    *authorize* is called before each command opens a connection, as
    ``authorize(scope, action=…, assume_yes=…)``, and raises to refuse.
    *other_environment* ``(env, action)`` returns another environment's URL,
    after checking that it may be read; given it, ``copy`` is added.
    *after_restore* is printed when a restore or copy finishes.
    """
    app = typer.Typer(
        name="db",
        help="Work with the database directly",
        no_args_is_help=True,
        rich_markup_mode="rich",
    )

    def connection():
        value = url()
        if value is None:
            raise typer.BadParameter("No database is configured")
        return make_url(value)

    def tool(target, name, args, **kwargs):
        return postgres_tool(
            target,
            name,
            args,
            image=_value(image) or DEFAULT_IMAGE,
            docker_localhost=_value(docker_localhost) or "localhost",
            **kwargs,
        )

    def where() -> str:
        return environment() or "the database"

    @app.command(context_settings={**_PASSTHROUGH, "help_option_names": []})
    def psql(
        ctx: Context,
        write: bool = Option(
            False, "--write", help="Allow writes. Passes the schema write gate first."
        ),
    ):
        """Explore the database using [cyan]psql[/cyan]

        The session is read-only unless [cyan]--write[/] is given. Every other
        argument is passed to psql, which runs in a container that sees the
        working directory.
        """
        env = {}
        if write:
            # A shell can run any statement, so it is gated as the widest scope.
            authorize("schema", action="psql --write")
        else:
            authorize("read", action="psql")
            # A setting, not a role: the connecting login may be able to write.
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        cwd = Path.cwd().resolve()
        flags = ["-v", f"{cwd}:{cwd}", "-w", str(cwd), *_as_user()]
        if stdin.isatty():
            flags.append("-t")
        command = tool(connection(), "psql", ctx.args, flags=flags, env=env)
        raise typer.Exit(command.run())

    @app.command(context_settings=_PASSTHROUGH)
    def dump(
        ctx: Context,
        dumpfile: str = Argument(
            None,
            help=f"Output file, or - for stdout. Default: {dump_prefix}-<env>-<date>.pg_dump",
        ),
    ):
        """Export the database using [cyan]pg_dump[/]

        Extra arguments are passed to pg_dump: -t/--table and -n/--schema to
        limit it, -s/--schema-only for the structure. Dumps are custom-format
        unless --schema-only is given.
        """
        authorize("read", action="dump")
        args = list(ctx.args)
        # Click fills the file argument with the first unknown option.
        if dumpfile is not None and dumpfile.startswith("-") and dumpfile != "-":
            args.insert(0, dumpfile)
            dumpfile = None
        if not ({"-s", "--schema-only"} & set(args)):
            args.insert(0, "--format=custom")
        command = tool(connection(), "pg_dump", args)

        if dumpfile == "-":
            raise typer.Exit(command.run(stdout=stdout.buffer))
        if dumpfile is None:
            label = environment() or "database"
            dumpfile = f"{dump_prefix}-{label}-{date.today().isoformat()}.pg_dump"
        with open(dumpfile, "wb") as dest:
            code = command.run(stdout=dest)
        if code != 0:
            raise typer.Exit(code)
        print(f"[green]Dumped to {dumpfile}[/]")

    @app.command()
    def restore(
        dumpfile: str = Argument(..., help="Custom-format dump, or - for stdin"),
        replace: bool = Option(
            False, "--replace", help="Drop the objects the dump contains first"
        ),
        create: bool = Option(False, "--create", help="Create the database if missing"),
        jobs: int = Option(None, "--jobs", "-j", help="Restore in parallel"),
        yes: bool = Option(
            False,
            "--yes",
            "-y",
            help="Skip the confirmation prompt where one is allowed",
        ),
    ):
        """Load a custom-format dump using [cyan]pg_restore[/]

        Objects are created as the connecting role, without the dump's owners
        and grants, which name another cluster's roles. A dump read from stdin
        can't be restored in parallel.
        """
        if dumpfile == "-":
            if jobs is not None:
                raise typer.BadParameter("--jobs needs a file, not stdin")
            source, name, flags, files = None, "stdin", [], []
        else:
            source = Path(dumpfile).resolve()
            if not source.is_file():
                raise typer.BadParameter(f"{dumpfile} is not a file")
            # The file itself, so its directory's permissions don't matter.
            name, flags, files = (
                source.name,
                ["-v", f"{source}:{source}:ro"],
                [str(source)],
            )
        authorize("data", action="restore", assume_yes=yes)
        target = connection()
        if not database_exists(target):
            if not create:
                raise typer.BadParameter(
                    f"{target.database} does not exist; --create creates it"
                )
            create_database(target)

        args = ["--verbose", *_ROLE_FREE, "--dbname", target.database]
        if replace:
            args += ["--clean", "--if-exists"]
        if jobs is not None:
            args += ["--jobs", str(jobs)]
        code = tool(target, "pg_restore", [*args, *files], flags=flags).run()
        if code != 0:
            # pg_restore carries on past errors and reports them at the end.
            print(f"[yellow]pg_restore exited with {code}; see its errors above[/]")
            raise typer.Exit(code)
        print(f"[green]Restored {name} into {target.database} ({where()})[/]")
        if after_restore:
            print(after_restore)

    @app.command()
    def tables(schema: str = Option(None, help="Only tables in this schema")):
        """List the database's tables"""
        authorize("read", action="list tables")
        sql = """
            SELECT table_schema, table_name FROM information_schema.tables
            WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
              AND (CAST(:schema AS text) IS NULL OR table_schema = :schema)
            ORDER BY table_schema, table_name
        """
        db = Database(connection())
        for row in db.run_query(sql, dict(schema=schema)):
            print(f"{row.table_schema}.{row.table_name}")

    @app.command()
    def disconnect(
        yes: bool = Option(
            False,
            "--yes",
            "-y",
            help="Skip the confirmation prompt where one is allowed",
        ),
    ):
        """End every other session connected to the database"""
        authorize("data", action="disconnect", assume_yes=yes)
        db = Database(connection())
        ended = db.run_query("""
            SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity
            WHERE pid <> pg_backend_pid() AND datname = current_database()
            """).scalar()
        db.session.commit()
        print(f"Ended {ended} sessions")

    if other_environment is None:
        return app

    @app.command()
    def copy(
        source: str = Argument(..., help="Environment to copy from"),
        table: list[str] = Option(
            [], "--table", "-t", help="Table to copy (repeatable)"
        ),
        schema: list[str] = Option(
            [], "--schema", "-n", help="Whole schema to copy (repeatable)"
        ),
        replace: bool = Option(
            False, "--replace", help="Drop and recreate objects the destination has"
        ),
        dry_run: bool = Option(False, "--dry-run", help="Print the commands and stop"),
        yes: bool = Option(
            False,
            "--yes",
            "-y",
            help="Skip the confirmation prompt where one is allowed",
        ),
    ):
        """Copy tables from SOURCE into the active environment

        [cyan]pg_dump[/] and [cyan]pg_restore[/] run here in containers, so the
        data passes through this machine. The restore is one transaction: it
        fails without changes if an object already exists, unless --replace is
        given.
        """
        destination = environment()
        if source == destination:
            raise typer.BadParameter("Source and destination are the same environment")
        if not table and not schema:
            raise typer.BadParameter("Name at least one --table or --schema to copy")

        source_url = other_environment(source, f"copy from {source}")
        if not dry_run:
            # Creates and may drop tables, so it is a schema write.
            authorize("schema", action=f"copy into {where()}", assume_yes=yes)

        dump_args = ["--format=custom", "--verbose"]
        for t in table:
            dump_args += ["--table", t]
        for s in schema:
            dump_args += ["--schema", s]
        target = connection()
        restore_args = ["--verbose", "--single-transaction", *_ROLE_FREE]
        if replace:
            restore_args += ["--clean", "--if-exists"]
        # Without a database, pg_restore writes SQL to stdout instead.
        restore_args += ["--dbname", target.database]

        dump_cmd = tool(make_url(source_url), "pg_dump", dump_args)
        restore_cmd = tool(target, "pg_restore", restore_args)
        if dry_run:
            # Plain echo, so the commands are not rewrapped.
            typer.echo(f"{dump_cmd.describe()} \\\n  | {restore_cmd.describe()}")
            return

        if not asyncio.run(pipe(dump_cmd, restore_cmd)):
            print(f"[red]Copy failed; {where()} is unchanged[/]")
            raise typer.Exit(1)
        print(f"[green]Copied into {where()}[/]")
        if after_restore:
            print(after_restore)

    return app
