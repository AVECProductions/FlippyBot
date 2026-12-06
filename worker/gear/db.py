"""DB helpers shared by worker services."""
import functools
import logging
import random
import time

from django.db import OperationalError, connection

log = logging.getLogger("flippy.db")


def retry_on_locked(fn=None, *, attempts: int = 6, base_delay: float = 0.25):
    """
    Retry a DB write when SQLite reports 'database is locked' (a WAL-mode
    reader→writer upgrade can fail immediately even with busy_timeout).
    No-op in practice on Postgres, where this error doesn't occur.
    """
    def deco(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            for i in range(attempts):
                try:
                    return func(*args, **kwargs)
                except OperationalError as e:
                    # Inside an outer atomic block a retry can't help (the transaction is
                    # already broken) — re-raise so the outermost retry_on_locked redoes it all.
                    if "locked" not in str(e).lower() or i == attempts - 1 or connection.in_atomic_block:
                        raise
                    delay = base_delay * (2 ** i) * random.uniform(0.8, 1.3)
                    log.debug(f"{func.__name__}: database locked, retry {i + 1} in {delay:.2f}s")
                    time.sleep(delay)
        return wrapper
    return deco(fn) if fn else deco
