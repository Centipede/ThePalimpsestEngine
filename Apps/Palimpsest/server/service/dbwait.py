"""
Database reachability and readability probe. Run by the entrypoint before
anything else, and usable by hand:

    docker compose exec api python -m service.dbwait

It exists because a TCP connect is not evidence of a working database, and a
successful login is not evidence of a usable one. Two failures in a row were
diagnosed through this module's absence:

  * The entrypoint used to open a socket and announce "postgres is accepting
    connections", which is true of a Postgres that will reject every login. A
    wrong password then produced a container that looked like it had booted and
    then served 503s from /api/health/ forever, with the reason visible only in
    a response body nobody reads.

  * A read-only role created without its GRANT connected and authenticated
    perfectly, so /api/health/'s `SELECT 1` passed -- and the first real request
    died on `permission denied for table auth_user`. The stack reported healthy
    and was not.

So this checks all three things, in the order in which they can fail, and says
which one did.

Four outcomes, four exit codes:

    0   connected, authenticated, and can read what Django needs
    1   nothing answered in time -- still starting, wrong host, wrong port,
        firewall
    2   the server answered and refused us -- credentials, pg_hba, database
        name. A retry cannot fix any of those, so this returns immediately
        rather than after a minute of identical failures.
    3   connected, but cannot read tables Django requires, or they are not
        there at all

Reaching the database needs no Django, and is attempted first, so a database
problem is never reported as a settings problem. The privilege check does need
the app registry -- see required_tables() for why that is worth the import.
"""

import os
import sys
import time

import psycopg

ATTEMPTS = int(os.environ.get("PALIMPSEST_DBWAIT_ATTEMPTS", "60"))
INTERVAL_SECONDS = 1
CONNECT_TIMEOUT_SECONDS = 5

# A FATAL from the server normally means "refused, and it will stay refused".
# These are the exceptions: the server is answering but not yet, or not right
# now, in a position to serve us.
TRANSIENT_MARKERS = (
    "the database system is starting up",
    "the database system is shutting down",
    "the database system is in recovery mode",
    "sorry, too many clients already",
    "connection on socket",
)

# Which models' tables must be readable for the service to answer a single
# authenticated request. Keyed on Django app labels and model names -- never on
# table names, because in shared mode those are the old app's (`testbooks_*`)
# and phase C renames them to `vault_*`. A label of None means every model in
# that app.
#
# auth.User and authtoken.Token are here because token authentication is the
# first thing every request touches, which is why a missing GRANT surfaces as
# "permission denied for table auth_user" regardless of what was being asked
# for. Everything else Django installs -- admin, contenttypes, sessions -- is
# reported but not fatal: it costs the admin and little else.
ESSENTIAL_MODELS = (
    ("vault", None),
    ("study", None),
    ("auth", "user"),
    ("authtoken", "token"),
)

PRIVILEGE_QUERY = """
    select v.table_name,
           c.oid is not null                                  as present,
           has_table_privilege(current_user, c.oid, 'SELECT')  as readable
    from unnest(%s::text[]) as v(table_name)
    left join pg_class c
           on c.oid = to_regclass('public.' || quote_ident(v.table_name))
    order by v.table_name
"""


def one_line(exc):
    """libpq messages arrive multi-line and double-spaced. Flatten them."""
    return " ".join(str(exc).split())


def is_rejection(message):
    """
    True when the server spoke to us and said no.

    Distinguishing this from "nothing is listening yet" is the whole value of
    this module: the two look identical through a socket, need opposite
    responses, and only one of them is worth waiting out.
    """
    lowered = message.lower()
    if any(marker in lowered for marker in TRANSIENT_MARKERS):
        return False
    return "fatal:" in lowered


def is_essential(model):
    label = model._meta.app_label
    name = model._meta.model_name
    return any(
        label == want_label and (want_name is None or name == want_name)
        for want_label, want_name in ESSENTIAL_MODELS
    )


def required_tables():
    """
    The tables Django will touch, as {table_name: essential}, read out of the
    app registry.

    Asking Django rather than listing names keeps the one thing this project is
    careful about intact: the legacy table names live in vault/models.py and
    nowhere else, so when phase C renames them to `vault_*` with
    AlterModelTable, this probe follows without being edited. include_auto_created
    picks up the M2M through tables, which are exactly the ones a hand-written
    list would forget.

    Returns None if Django cannot be set up at all -- that is not this module's
    failure to report, and the next step of the boot will report it properly.
    """
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "service.settings")
    try:
        import django
        from django.apps import apps

        django.setup()
    except Exception as exc:  # noqa: BLE001 - reported, then deferred to Django
        print(f"dbwait: skipping the privilege check -- Django did not start: {one_line(exc)}")
        return None

    # Several models can share one table -- proxy models and multi-table
    # inheritance both do it -- so a table is essential if ANY model on it is.
    # A dict comprehension here is wrong, and silently: DRF defines both Token
    # and TokenProxy on authtoken_token, TokenProxy sorts later in the registry,
    # and it would overwrite the essential verdict with its own. That would have
    # downgraded the one table token authentication reads on every single
    # request to "not required".
    tables = {}
    for model in apps.get_models(include_auto_created=True):
        table = model._meta.db_table
        tables[table] = tables.get(table, False) or is_essential(model)
    return tables


def classify(rows, essential_by_table):
    """
    Split query rows into (missing, unreadable, advisory).

    `missing` is its own category rather than a kind of unreadable because in
    shared mode it means something quite different and worse: the live schema is
    not the one these models describe. That is risks 9 and 10 in the migration document,
    and "the table is not there" should never be reported as "you forgot a
    GRANT".
    """
    missing, unreadable, advisory = [], [], []
    for table_name, present, readable in rows:
        if present and readable:
            continue
        target = missing if not present else unreadable
        if essential_by_table.get(table_name, False):
            target.append(table_name)
        else:
            advisory.append(table_name)
    return missing, unreadable, advisory


def check_privileges(conn):
    """Returns an exit code: 0 if everything essential is readable, else 3."""
    essential_by_table = required_tables()
    if essential_by_table is None:
        return 0

    with conn.cursor() as cursor:
        cursor.execute(PRIVILEGE_QUERY, (sorted(essential_by_table),))
        rows = cursor.fetchall()

    missing, unreadable, advisory = classify(rows, essential_by_table)

    if advisory:
        print(
            f"dbwait: not readable, but not required: {', '.join(advisory)}. "
            "The Django admin and anything using contenttypes will fail; the API will not."
        )

    if not missing and not unreadable:
        print(f"dbwait: SELECT confirmed on all {len(rows)} tables Django needs")
        return 0

    if unreadable:
        print(f"dbwait: PERMISSION DENIED on: {', '.join(unreadable)}", file=sys.stderr)
        print(
            "dbwait: the login works but the role cannot read these. A SELECT grant is\n"
            "dbwait: per-database and silently does nothing when run against the wrong\n"
            "dbwait: one, so check \\conninfo first, then as the table owner:\n"
            "dbwait:     GRANT SELECT ON ALL TABLES IN SCHEMA public TO <role>;\n"
            "dbwait:     ALTER DEFAULT PRIVILEGES IN SCHEMA public\n"
            "dbwait:         GRANT SELECT ON TABLES TO <role>;",
            file=sys.stderr,
        )

    if missing:
        print(f"dbwait: NOT PRESENT in this database: {', '.join(missing)}", file=sys.stderr)
        print(
            "dbwait: the connection is fine; the schema is not what these models expect.\n"
            "dbwait: In shared mode that means the live database has drifted from them --\n"
            "dbwait: read \\d on the real tables and treat the database as the authority.\n"
            "dbwait: In own mode it usually just means migrations have not run yet.",
            file=sys.stderr,
        )

    return 3


def connection_kwargs():
    missing = [
        name
        for name in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_HOST")
        if not os.environ.get(name)
    ]
    if missing:
        print(
            f"dbwait: not set: {', '.join(missing)}. See docker/env/postgres.env.example.",
            file=sys.stderr,
        )
        raise SystemExit(2)

    return {
        "host": os.environ["POSTGRES_HOST"],
        "port": os.environ.get("POSTGRES_PORT", "5432"),
        "dbname": os.environ["POSTGRES_DB"],
        "user": os.environ["POSTGRES_USER"],
        "password": os.environ["POSTGRES_PASSWORD"],
        "connect_timeout": CONNECT_TIMEOUT_SECONDS,
    }


def main():
    kwargs = connection_kwargs()
    mode = os.environ.get("PALIMPSEST_DB_MODE", "own")
    target = f"{kwargs['user']}@{kwargs['host']}:{kwargs['port']}/{kwargs['dbname']}"

    print(f"dbwait: connecting to {target} (PALIMPSEST_DB_MODE={mode})")
    if mode == "shared":
        print("dbwait: shared mode -- this is the OLD PRODUCTION database.")

    last = None
    for attempt in range(1, ATTEMPTS + 1):
        try:
            conn = psycopg.connect(**kwargs)
        except Exception as exc:  # noqa: BLE001 - every failure is reported, by class
            message = one_line(exc)

            if is_rejection(message):
                print(
                    f"dbwait: REFUSED by {kwargs['host']}:{kwargs['port']}: {message}",
                    file=sys.stderr,
                )
                print(
                    "dbwait: the server answered and rejected the login, so waiting will "
                    "not help. Check POSTGRES_USER / POSTGRES_PASSWORD / POSTGRES_DB in "
                    "docker/env/postgres.env, and that the server's pg_hba.conf admits "
                    "that role from this host.",
                    file=sys.stderr,
                )
                return 2

            # Only announce waiting once, then stay quiet until it matters.
            if last != message:
                print(f"dbwait: waiting ({message})")
                last = message
            time.sleep(INTERVAL_SECONDS)
            continue

        with conn:
            with conn.cursor() as cursor:
                cursor.execute("SELECT version()")
                version = cursor.fetchone()[0]

            print(f"dbwait: connected and queried {target} on attempt {attempt}")
            print(f"dbwait: {version}")

            # Only in shared mode. In own mode this role owns the database, and
            # the tables legitimately do not exist until the migrate step that
            # runs seconds from now -- so the check would fail every cold boot
            # for no reason.
            if mode != "shared":
                return 0
            return check_privileges(conn)

    print(
        f"dbwait: no answer from {kwargs['host']}:{kwargs['port']} after "
        f"{ATTEMPTS} attempts. Last error: {last}",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
