import asyncio
import sys
from os import environ
from pathlib import Path
from typing import Optional

import aiofiles
from sqlalchemy.engine import Engine

from macrostrat.utils import get_logger

from .stream_utils import print_stdout, print_stream_progress
from .utils import _create_command

log = get_logger(__name__)


async def pg_dump(
    engine: Engine,
    *,
    command_prefix: Optional[list] = None,
    args: list = [],
    postgres_container: str = "postgres:15",
    user: Optional[str] = "postgres",
    stdout=asyncio.subprocess.PIPE,
    custom_format: bool = True,
):
    _args = []
    if custom_format:
        _args.append("-Fc")

    # In a local container PGUSER carries the URL's user, which -U would override.
    if user is not None and (command_prefix is not None or not engine.url.username):
        _args += ["-U", user]
    _args += args

    _cmd, env = _create_command(
        engine,
        "pg_dump",
        args=_args,
        prefix=command_prefix,
        container=postgres_container,
    )

    return await asyncio.create_subprocess_exec(
        *_cmd,
        stdout=stdout,
        stderr=asyncio.subprocess.PIPE,
        env={**environ, **env},
    )


async def pg_dump_to_file(engine: Engine, dumpfile: Path | None, **kwargs):
    if dumpfile is None or dumpfile == sys.stdout:
        # Inherited, so a binary dump reaches stdout unaltered.
        proc = await pg_dump(engine, stdout=None, **kwargs)
        await print_stdout(proc.stderr)
        await proc.wait()
        return
    proc = await pg_dump(engine, **kwargs)
    # Open dump file as an async stream
    async with aiofiles.open(dumpfile, mode="wb") as dest:
        await asyncio.gather(
            asyncio.create_task(print_stream_progress(proc.stdout, dest)),
            asyncio.create_task(print_stdout(proc.stderr)),
        )
