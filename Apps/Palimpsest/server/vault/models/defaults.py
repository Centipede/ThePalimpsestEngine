"""
Callable defaults for JSON columns.

They live in a module of their own because a migration records a default by
import path, so every one of these names is referenced from
`vault/migrations/0002_*.py` and must keep both its name and its location. That
is the only reason this file is not simply a few functions at the top of the
module that uses each one.

The shapes are the production ones. A default that disagrees with what the live
rows hold is worse than no default at all: it reads as a value rather than as an
absence, and the code that consumes it cannot tell the difference.
"""


def content_hint():
    """
    Per-page and per-section presentation hints.

    `category` is open-ended -- text, toc, index, misc and whatever else a book
    turns out to need.
    """
    return {"category": "text", "ignore_in_search": False, "collapsed": False}


def segment_coverage():
    """
    Which part of a section an LSSegment covers.

    All four bounds are None in a fresh segment, meaning "not yet determined".
    """
    return {
        "paragraph_first": None,
        "paragraph_last": None,
        "character_first": None,
        "character_last": None,
    }


def inforecord_content():
    """An empty info record. The shape depends entirely on `kind`."""
    return {}


def inforecord_progress():
    return {"phase": 1, "processed_pct": 0}


def gather_info_status():
    """
    A gather-info job that is not yet ready to run.

    The `phase` key is **absent** rather than present-and-None, and that
    distinction is load-bearing on the old server: in JSONB a stored null is a
    JSON null, not SQL NULL, so `{'phase': None}` still matches the runner's
    `gather_info_status__phase__isnull=False` filter and the job would be picked
    up and mis-run. Nothing in this backend runs jobs yet, but the rows are
    shared with a server that does, so the shape is not ours to simplify.
    """
    return {
        "remaining_blocks": None,
        "remaining_facets": None,
        "pyramid_attempts": None,
    }


def match_identity_status():
    """
    Per-section cursor for a match-identity job.

    None means "not yet seeded" and [] means "done" -- the same convention the
    gather-info cursors use, and what lets a job exist before anyone has looked
    at what is in its section.
    """
    return {"remaining_context_ids": None}
