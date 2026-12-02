"""PostgreSQL client tools run in a container, given a connection without argv.

The connection goes to the tool as ``PG*`` variables forwarded by name
(``-e PGPASSWORD``, no value), so the password is in neither the command line
nor ``docker inspect`` of anything that outlives the command.
"""

import asyncio
import shlex
import subprocess
from dataclasses import dataclass, field
from os import environ
from typing import Iterable, Optional

from sqlalchemy.engine import URL, make_url

from .stream_utils import print_stdout, print_stream_progress

DEFAULT_IMAGE = "postgres:15"
REDACTED = "«redacted»"


def libpq_environment(
    url: URL | str, docker_localhost: str = "localhost"
) -> dict[str, str]:
    """Connection settings for a libpq tool, as ``PG*`` variables."""
    url = make_url(url)
    # On macOS and Windows a container reaches the host by another name.
    host = (url.host or "localhost").replace("localhost", docker_localhost)
    env = {
        "PGHOST": host,
        "PGPORT": str(url.port or 5432),
        "PGUSER": url.username,
        "PGPASSWORD": url.password,
        "PGDATABASE": url.database,
        "PGAPPNAME": url.query.get("application_name"),
    }
    return {k: v for k, v in env.items() if v is not None}


def docker_run_args(
    image: str = DEFAULT_IMAGE,
    *,
    env: Iterable[str] = (),
    flags: Iterable[str] = (),
) -> list[str]:
    """``docker run`` up to the image, forwarding the variables named in *env*."""
    cmd = ["docker", "run", "-i", "--rm", "--network", "host"]
    cmd += ["--attach", "stdin", "--attach", "stdout", "--attach", "stderr"]
    cmd += ["--log-driver", "none"]
    for name in env:
        cmd += ["-e", name]
    return [*cmd, *flags, image]


@dataclass
class ToolCommand:
    """A command and the variables it needs on top of this process's own."""

    args: list[str]
    env: dict[str, str] = field(default_factory=dict)

    def describe(self) -> str:
        """The command as a shell line, its password masked."""
        shown = {k: REDACTED if k == "PGPASSWORD" else v for k, v in self.env.items()}
        return " ".join(
            [*(f"{k}={v}" for k, v in shown.items()), shlex.join(self.args)]
        )

    def run(self, **kwargs) -> int:
        """Run to completion; its exit status."""
        return subprocess.run(
            self.args, env={**environ, **self.env}, **kwargs
        ).returncode

    async def start(self, **kwargs) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            *self.args, env={**environ, **self.env}, **kwargs
        )


def postgres_tool(
    url: URL | str,
    tool: str,
    args: Iterable[str] = (),
    *,
    image: str = DEFAULT_IMAGE,
    docker_localhost: str = "localhost",
    flags: Iterable[str] = (),
    env: Optional[dict[str, str]] = None,
) -> ToolCommand:
    """*tool* (``psql``, ``pg_dump``, ``pg_restore``…) connected to *url*."""
    tool_env = {**libpq_environment(url, docker_localhost), **(env or {})}
    prefix = docker_run_args(image, env=tool_env, flags=flags)
    return ToolCommand([*prefix, tool, *args], tool_env)


async def pipe(
    source: ToolCommand, destination: ToolCommand, *, prefix: str = "Copied"
) -> bool:
    """Pipe *source*'s output into *destination*; whether both succeeded."""
    out = await source.start(
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    into = await destination.start(
        stdin=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        await asyncio.gather(
            print_stream_progress(out.stdout, into.stdin, prefix=prefix),
            print_stdout(out.stderr),
            print_stdout(into.stderr),
        )
        return (await out.wait(), await into.wait()) == (0, 0)
    except asyncio.CancelledError:
        # `docker run` forwards SIGTERM, so a single-transaction restore rolls back.
        for proc in (out, into):
            if proc.returncode is None:
                proc.terminate()
                await proc.wait()
        raise
