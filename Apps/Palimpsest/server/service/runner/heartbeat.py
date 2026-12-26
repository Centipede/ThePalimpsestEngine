"""
The heartbeat: one timestamp in one file.

Deliberately not a row. Phase B of the migration blocks DDL from this side, so
there is no table to add -- but even with a free hand this would stay a file. It
wants no transaction, no migration and no schema, it is written once a tick
forever, and the thing that reads it most often is a container healthcheck that
should not need a database at all.

Written through a temporary file and `os.replace`, so a reader never sees a
half-written one; `replace` is atomic within a filesystem, and the temporary is
made in the same directory for exactly that reason.

The file holds an ISO-8601 timestamp as text as well as carrying an mtime. The
mtime is what the healthcheck uses (one `stat`, no parsing); the text is for the
person who runs `cat` on it, and for `/api/health/`, which would rather report a
timestamp the runner wrote than one the filesystem inferred.
"""

import os
import tempfile
from datetime import datetime, timezone


def write(path, now=None):
    """Stamp the heartbeat. Returns the moment written."""
    moment = now or datetime.now(timezone.utc)
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)

    handle, temporary = tempfile.mkstemp(dir=directory, prefix=".heartbeat-")
    try:
        with os.fdopen(handle, "w") as stream:
            stream.write(moment.isoformat())
        os.replace(temporary, path)
    except BaseException:
        # A failed write must not leave the directory littered with temporaries:
        # this runs once a tick, for ever.
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return moment


def read(path):
    """
    What the file says, or None if there is none.

    Returns (moment, age_seconds). The moment is parsed from the text; the age is
    taken from it rather than from the mtime, so that the two cannot disagree in
    a report.
    """
    try:
        with open(path) as stream:
            text = stream.read().strip()
    except FileNotFoundError:
        return None, None

    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        # A file we cannot parse is worse than no file: it means something other
        # than the runner is writing here. Say so by reporting it as missing
        # rather than guessing an age.
        return None, None

    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - moment).total_seconds()
    return moment, age


def is_stale(path, stale_seconds):
    """
    Whether the heartbeat is older than it should be.

    A missing heartbeat is **not** stale: the runner may simply never have
    started, and reporting a stack that has no runner as a broken one would make
    the signal useless on every machine that runs the api alone.
    """
    _, age = read(path)
    if age is None:
        return False
    return age > stale_seconds
