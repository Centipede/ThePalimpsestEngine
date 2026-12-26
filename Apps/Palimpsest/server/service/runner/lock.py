"""
Exactly one runner, asserted rather than assumed.

Two runners over one job table would double every model call, which is the one
mistake here that costs money rather than time. `pg_try_advisory_lock` makes it
an assertion: free, no table of its own, and Postgres is already there.

**The trap this module exists for.** A session-level advisory lock dies with its
connection, silently. Django reconnects transparently, so a dropped connection
leaves a loop running with no lock, no error and nothing in the log -- and the
next runner to start takes the lock and runs beside it. Taking the lock once at
startup and trusting it for the life of the process is therefore wrong, and
looks right for months.

So `assert_sole_runner` is called **every tick**, and it does two things rather
than one: it asks whether *this* connection still holds the lock, and only tries
to take it when it does not. That ordering is what makes it safe to call
repeatedly. Trying unconditionally would succeed re-entrantly -- the same session
may lock the same key many times, each needing its own unlock -- and balancing
those acquisitions across a reconnect is a counting problem with a silent wrong
answer at the end of it.

The key is a pair of int4s, not one int8, so that the `pg_locks` query can
compare against the pair directly instead of shifting a bigint apart.
"""

from django.db import connection

from service.runner.config import LOCK_CLASS, LOCK_KEY


class LockLost(Exception):
    """Another process holds the runner lock. The loop's cue to exit."""


def _held_by_this_connection():
    """
    Whether this very backend holds the lock, asked of `pg_locks`.

    Both sides are cast to bigint: `classid` and `objid` are `oid`, and whether
    an integer parameter compares to an oid without complaint depends on which
    integer type the driver chose to send. Casting removes the question.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT EXISTS (
                SELECT 1 FROM pg_locks
                WHERE locktype = 'advisory'
                  AND classid::bigint = %s
                  AND objid::bigint = %s
                  AND objsubid = 2
                  AND pid = pg_backend_pid()
                  AND granted
            )
            """,
            [LOCK_CLASS, LOCK_KEY],
        )
        return bool(cursor.fetchone()[0])


def _take():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_try_advisory_lock(%s::int, %s::int)", [LOCK_CLASS, LOCK_KEY]
        )
        return bool(cursor.fetchone()[0])


def assert_sole_runner():
    """
    Hold the runner lock, or raise `LockLost`.

    Returns True when the lock had to be taken (a first tick, or the first tick
    after a reconnect) and False when it was already held. The loop logs the
    former: a re-acquisition mid-life means the connection dropped, which is
    worth seeing even though it was handled.
    """
    if _held_by_this_connection():
        return False

    if not _take():
        raise LockLost(
            f"another process holds the runner advisory lock "
            f"({LOCK_CLASS}, {LOCK_KEY}); this one will exit rather than run "
            f"a second slice over the same job table"
        )
    return True


def release():
    """
    Give the lock up.

    Only for an orderly exit and for tests: a crash releases it by closing the
    connection, which is the whole reason it is an advisory lock and not a row.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_unlock(%s::int, %s::int)", [LOCK_CLASS, LOCK_KEY]
        )
        return bool(cursor.fetchone()[0])
