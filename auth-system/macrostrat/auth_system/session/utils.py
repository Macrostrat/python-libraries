import inspect

from starlette.concurrency import run_in_threadpool


async def call_store(fn, *args):
    """Call a store method, which may be sync or async."""
    if inspect.iscoroutinefunction(fn):
        return await fn(*args)
    return await run_in_threadpool(fn, *args)
