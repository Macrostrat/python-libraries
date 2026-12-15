from os import environ
from pathlib import Path

from rich import print

from macrostrat.utils import cmd

from .packages import local_package_paths


def install_packages(
    path: Path = Path.cwd(),
    omit: list[str] = [],
    skip_root: bool = False,
    virtualenvs: bool = False,
):
    """Install all packages in the root project's virtual environment."""
    lock_cmd = "uv lock"

    extra_env = {}

    for k, fp in local_package_paths(path).items():
        if k in omit:
            continue
        print(f"Locking dependencies for [bold cyan]{k}[/]...")

        cmd(
            lock_cmd,
            cwd=fp,
            env={**environ, **extra_env},
        )
        print()
    if not skip_root:
        print(f"Installing project...")
        cmd(lock_cmd)
        cmd("uv sync")
