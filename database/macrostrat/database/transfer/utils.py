from urllib.parse import quote

from rich.console import Console
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import URL

from macrostrat.utils import ApplicationError, get_logger

from ..utils import create_database, database_exists, drop_database

console = Console()

log = get_logger(__name__)


def _docker_local_run_args(postgres_container: str = "postgres:15"):
    return [
        "docker",
        "run",
        "-i",
        "--network",
        "host",
        "--attach",
        "stdin",
        "--attach",
        "stdout",
        "--attach",
        "stderr",
        "--log-driver",
        "none",
        "--rm",
        postgres_container,
    ]


def _create_database_if_not_exists(
    _url: URL, *, create=False, allow_exists=True, overwrite=False
):
    database = _url.database
    if overwrite:
        create = True
    db_exists = database_exists(_url)
    if db_exists:
        msg = f"Database [bold underline]{database}[/] already exists"
        if overwrite:
            console.print(f"{msg}, overwriting")
            drop_database(_url, force=False)
            db_exists = False
        elif not allow_exists:
            raise ApplicationError(msg, details="Use `--overwrite` to overwrite")
        else:
            console.print(msg)

    if create and not db_exists:
        console.print(f"Creating database [bold cyan]{database}[/]")
        create_database(_url)

    if not db_exists and not create:
        raise ApplicationError(
            f"Database [bold cyan]{database}[/] does not exist. ",
            "Use `--create` to create it.",
        )


def _create_command(
    engine: Engine,
    *command,
    args: list[str] | None = None,
    prefix: list[str] | None = None,
    container="postgres:16",
    dbname_flag: str | None = None,
) -> tuple[list[str], dict[str, str]]:
    """The command and the variables to run it with.

    In a local container the connection goes in ``PG*`` variables, out of argv.
    A custom *prefix* (a pod, a remote shell) can't carry them, so it gets a URL.
    """
    from .tools import docker_run_args, libpq_environment

    if args is None:
        args = []

    if prefix is None:
        env = libpq_environment(engine.url)
        target = [dbname_flag, engine.url.database] if dbname_flag else []
        _cmd = [*docker_run_args(container, env=env), *command, *target, *args]
        log.info(" ".join(_cmd))
        return _cmd, env

    # Strip the SQLAlchemy dialect suffix (e.g. +psycopg) — pg_dump/pg_restore
    # only understand plain postgresql:// URLs.  Also expand any *** password
    # masking so the subprocess receives the real credentials.
    pg_url = raw_database_url(engine.url.set(drivername="postgresql"))
    target = [dbname_flag, pg_url] if dbname_flag else [pg_url]
    return [*prefix, *command, *target, *args], {}


def raw_database_url(url: URL):
    """Replace the password asterisks with the actual password, in order to pass to other commands."""
    _url = str(url)
    if "***" not in _url or url.password is None:
        return _url
    return _url.replace("***", quote(url.password, safe=""))
