"""The `db` command group and the container tools beneath it."""

import subprocess
import sys

import pytest
from sqlalchemy.engine import make_url
from typer.testing import CliRunner

from macrostrat.database import Database
from macrostrat.database.cli import create_database_cli
from macrostrat.database.transfer import ToolCommand, libpq_environment, postgres_tool
from macrostrat.database.transfer.utils import _create_command
from macrostrat.database.utils import drop_database, temporary_database

URL = "postgresql://admin:s3cr%40t@localhost:5433/field"
runner = CliRunner()


def test_connection_goes_in_variables_not_argv():
    env = libpq_environment(URL, docker_localhost="host.docker.internal")
    assert env == {
        "PGHOST": "host.docker.internal",
        "PGPORT": "5433",
        "PGUSER": "admin",
        "PGPASSWORD": "s3cr@t",
        "PGDATABASE": "field",
    }
    command = postgres_tool(URL, "pg_dump", ["-t", "x"], image="postgres:16")
    assert "s3cr@t" not in " ".join(command.args)
    assert command.args[-4:] == ["postgres:16", "pg_dump", "-t", "x"]
    assert "-e" in command.args and "PGPASSWORD" in command.args
    assert "s3cr@t" not in command.describe()


def test_transfer_commands_use_variables_unless_given_a_prefix():
    engine_url = make_url(URL)

    class Engine:
        url = engine_url

    cmd, env = _create_command(Engine, "pg_restore", args=["-j", "2"], dbname_flag="-d")
    assert cmd[-5:] == ["pg_restore", "-d", "field", "-j", "2"]
    assert env["PGPASSWORD"] == "s3cr@t"
    # A pod or remote shell can't receive the variables, so it gets a URL.
    cmd, env = _create_command(Engine, "pg_dump", prefix=["kubectl", "exec"])
    assert cmd[:3] == ["kubectl", "exec", "pg_dump"] and env == {}


@pytest.fixture
def ran(monkeypatch):
    calls = []

    def run(self, **kwargs):
        calls.append(self)
        return 0

    monkeypatch.setattr(ToolCommand, "run", run)
    return calls


def _cli(**kwargs):
    checks = []

    def authorize(scope, *, action=None, assume_yes=False):
        checks.append((scope, action))

    app = create_database_cli(
        lambda: URL, authorize=authorize, environment=lambda: "local", **kwargs
    )
    return app, checks


def test_psql_is_read_only_unless_asked(ran):
    app, checks = _cli()
    assert runner.invoke(app, ["psql", "-c", "select 1"]).exit_code == 0
    assert ran[0].env["PGOPTIONS"] == "-c default_transaction_read_only=on"
    assert ran[0].args[-3:] == ["psql", "-c", "select 1"]
    assert runner.invoke(app, ["psql", "--write"]).exit_code == 0
    assert "PGOPTIONS" not in ran[1].env
    assert checks == [("read", "psql"), ("schema", "psql --write")]


def test_dump_defaults(ran, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    app, checks = _cli(dump_prefix="field")
    result = runner.invoke(app, ["dump", "-t", "public.x"])
    assert result.exit_code == 0, result.output
    assert ran[0].args[-3:] == ["--format=custom", "-t", "public.x"]
    assert list(tmp_path.glob("field-local-*.pg_dump"))
    runner.invoke(app, ["dump", "out.sql", "--schema-only"])
    assert "--format=custom" not in ran[1].args
    assert checks == [("read", "dump"), ("read", "dump")]


def test_a_refusal_stops_the_command(ran):
    def refuse(scope, **kwargs):
        raise RuntimeError("refused")

    app = create_database_cli(lambda: URL, authorize=refuse)
    assert runner.invoke(app, ["psql"]).exit_code != 0
    assert ran == []


def test_copy_needs_another_environment(ran):
    app, _ = _cli()
    from typer.main import get_command

    assert "copy" not in get_command(app).commands

    sources = []

    def other(env, action):
        sources.append((env, action))
        return "postgresql://reader:pw@db.example.org/field"

    app, checks = _cli(other_environment=other)
    result = runner.invoke(app, ["copy", "production", "-t", "public.x", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert sources == [("production", "copy from production")]
    assert checks == []  # a dry run writes nothing
    assert "PGHOST=db.example.org" in result.output
    assert (
        "--single-transaction --no-owner --no-privileges --dbname field"
        in result.output
    )
    assert "pw" not in result.output.replace("PGPASSWORD", "")
    assert runner.invoke(app, ["copy", "local", "-t", "x"]).exit_code != 0


# Typer's test runner swaps sys.stdin for a text buffer; the container needs the real one.
_RESTORE_FROM_STDIN = """
import sys
from macrostrat.database.cli import create_database_cli
app = create_database_cli(lambda: sys.argv[1])
app(["restore", "-", "--replace"])
"""


def test_restore_from_stdin_cannot_run_in_parallel(ran):
    app, checks = _cli()
    assert runner.invoke(app, ["restore", "-", "-j", "2"]).exit_code != 0
    assert ran == [] and checks == []


@pytest.fixture
def scratch(database_url):
    url = make_url(str(database_url)).set(database="database_cli")
    with temporary_database(url, force_drop=True) as engine:
        Database(engine).run_sql(
            "CREATE TABLE public.levels (id serial PRIMARY KEY, name text);"
            "INSERT INTO public.levels (name) VALUES ('one'), ('two');",
            raise_errors=True,
        )
        yield engine.url
        engine.dispose()


def test_dump_and_restore_through_containers(scratch, tmp_path):
    source = scratch.render_as_string(hide_password=False)
    target = scratch.set(database="database_cli_restored")
    dumpfile = tmp_path / "levels.pg_dump"
    tmp_path.chmod(0o755)

    app = create_database_cli(lambda: source)
    result = runner.invoke(app, ["tables", "--schema", "public"])
    assert "public.levels" in result.output
    result = runner.invoke(app, ["dump", str(dumpfile), "-t", "public.levels"])
    assert result.exit_code == 0, result.output

    restored = create_database_cli(lambda: target.render_as_string(hide_password=False))
    assert runner.invoke(restored, ["restore", str(dumpfile)]).exit_code != 0
    try:
        result = runner.invoke(restored, ["restore", str(dumpfile), "--create"])
        assert result.exit_code == 0, result.output
        db = Database(target)
        assert db.run_query("SELECT count(*) FROM public.levels").scalar() == 2
        # Its open transaction would block the restore's DROP.
        db.session.close()
        # A pipe from `db dump -`, replacing what the file restored.
        with open(dumpfile, "rb") as piped:
            code = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    _RESTORE_FROM_STDIN,
                    target.render_as_string(hide_password=False),
                ],
                stdin=piped,
                timeout=120,
            ).returncode
        assert code == 0
        assert db.run_query("SELECT count(*) FROM public.levels").scalar() == 2
        db.session.close()
        db.engine.dispose()
    finally:
        drop_database(target, force=True)
