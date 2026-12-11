"""
Tests for the connection-failure classification in service/dbwait.py.

This is a small function carrying a lot of weight in both directions, and both
failure modes are expensive:

  * Call a rejection transient, and a wrong password in shared mode becomes a
    minute of identical waiting followed by a timeout that names the wrong
    cause -- which is roughly the behaviour this module was written to replace.
  * Call a transient failure a rejection, and a cold `--profile own-db` boot
    dies during initdb, when waiting was the entire point of the probe.

The messages below are real libpq text, kept verbatim (including libpq's double
space after FATAL:) so the markers are matched against what Postgres actually
sends rather than a paraphrase of it.
"""

from django.test import SimpleTestCase

from service import dbwait

PASSWORD_FAILED = (
    'connection failed: connection to server at "10.0.0.1", port 20302 failed: '
    'FATAL:  password authentication failed for user "palimpsest"'
)
NO_SUCH_DATABASE = (
    'connection failed: connection to server at "10.0.0.1", port 20302 failed: '
    'FATAL:  database "palimpsest" does not exist'
)
NO_PG_HBA_ENTRY = (
    'connection failed: connection to server at "10.0.0.1", port 20302 failed: '
    'FATAL:  no pg_hba.conf entry for host "172.18.0.3", user "palimpsest", '
    'database "palimpsest", no encryption'
)
STARTING_UP = (
    'connection failed: connection to server at "127.0.0.1", port 5432 failed: '
    "FATAL:  the database system is starting up"
)
TOO_MANY_CLIENTS = (
    'connection failed: connection to server at "127.0.0.1", port 5432 failed: '
    "FATAL:  sorry, too many clients already"
)
REFUSED = (
    'connection failed: connection to server at "10.0.0.1", port 20302 failed: '
    "Connection refused\n\tIs the server running on that host and accepting "
    "TCP/IP connections?"
)
TIMEOUT = 'connection failed: connection to server at "10.0.0.9", port 20302 failed: timeout expired'
UNKNOWN_HOST = 'connection failed: could not translate host name "db" to address: '


class RejectionTests(SimpleTestCase):
    """The server answered and said no. Waiting cannot change any of these."""

    def test_wrong_password_is_a_rejection(self):
        self.assertTrue(dbwait.is_rejection(PASSWORD_FAILED))

    def test_missing_database_is_a_rejection(self):
        self.assertTrue(dbwait.is_rejection(NO_SUCH_DATABASE))

    def test_pg_hba_refusal_is_a_rejection(self):
        """The likeliest shared-mode failure after the password itself."""
        self.assertTrue(dbwait.is_rejection(NO_PG_HBA_ENTRY))


class TransientTests(SimpleTestCase):
    """Worth waiting out -- the probe must keep retrying on all of these."""

    def test_starting_up_is_transient_despite_being_fatal(self):
        """
        The case that makes a bare 'FATAL means stop' rule wrong: initdb's
        restart window is announced as a FATAL, and it is precisely the window
        the probe exists to sit through.
        """
        self.assertFalse(dbwait.is_rejection(STARTING_UP))

    def test_too_many_clients_is_transient(self):
        self.assertFalse(dbwait.is_rejection(TOO_MANY_CLIENTS))

    def test_connection_refused_is_transient(self):
        self.assertFalse(dbwait.is_rejection(REFUSED))

    def test_timeout_is_transient(self):
        self.assertFalse(dbwait.is_rejection(TIMEOUT))

    def test_unresolvable_host_is_transient(self):
        """A compose service name resolves only once its container exists."""
        self.assertFalse(dbwait.is_rejection(UNKNOWN_HOST))


class OneLineTests(SimpleTestCase):
    def test_multiline_libpq_message_becomes_one_line(self):
        self.assertEqual(
            dbwait.one_line(OSError(REFUSED)),
            'connection failed: connection to server at "10.0.0.1", port 20302 '
            "failed: Connection refused Is the server running on that host and "
            "accepting TCP/IP connections?",
        )

    def test_libpq_double_space_is_collapsed(self):
        self.assertIn("FATAL: password authentication failed", dbwait.one_line(OSError(PASSWORD_FAILED)))


class ClassifyTests(SimpleTestCase):
    """
    Splitting the privilege query's rows three ways.

    `missing` and `unreadable` are separate categories on purpose: in shared
    mode an absent table means the live schema has drifted from these models,
    which is a different problem with a different fix from a forgotten GRANT,
    and reporting one as the other sends you looking in the wrong place.
    """

    ESSENTIAL = {
        "testbooks_book": True,
        "auth_user": True,
        "authtoken_token": True,
        "django_admin_log": False,
        "django_content_type": False,
    }

    def classify(self, rows):
        return dbwait.classify(rows, self.ESSENTIAL)

    def test_everything_readable_is_all_clear(self):
        rows = [(name, True, True) for name in self.ESSENTIAL]
        self.assertEqual(self.classify(rows), ([], [], []))

    def test_present_but_unreadable_essential_table(self):
        """The read-only role created without its GRANT."""
        rows = [("auth_user", True, False), ("testbooks_book", True, True)]
        self.assertEqual(self.classify(rows), ([], ["auth_user"], []))

    def test_absent_essential_table_is_missing_not_unreadable(self):
        rows = [("testbooks_book", False, None)]
        self.assertEqual(self.classify(rows), (["testbooks_book"], [], []))

    def test_non_essential_tables_are_advisory_whichever_way_they_fail(self):
        """Losing the admin is not a reason to refuse to boot the API."""
        rows = [("django_admin_log", True, False), ("django_content_type", False, None)]
        missing, unreadable, advisory = self.classify(rows)
        self.assertEqual((missing, unreadable), ([], []))
        self.assertEqual(sorted(advisory), ["django_admin_log", "django_content_type"])

    def test_an_unknown_table_is_treated_as_advisory(self):
        """Absent from the registry means nothing here requires it."""
        rows = [("something_else", True, False)]
        self.assertEqual(self.classify(rows), ([], [], ["something_else"]))


class EssentialModelTests(SimpleTestCase):
    """
    What counts as essential, resolved through the app registry rather than a
    list of table names -- so that phase C's rename to vault_* needs no edit
    here. These assertions are about Django labels; the table names they map to
    are vault/models.py's business.
    """

    def test_library_models_are_essential(self):
        from vault.models import Author, Book, Topic

        for model in (Author, Book, Topic):
            self.assertTrue(dbwait.is_essential(model), model.__name__)

    def test_m2m_through_models_are_essential(self):
        """
        The tables a hand-written list forgets. Book.topics and Book.by_authors
        are auto-created through models in the vault app, so the app-label rule
        catches them without naming them.
        """
        from vault.models import Book

        through = [f.remote_field.through for f in Book._meta.local_many_to_many]
        self.assertEqual(len(through), 2)
        for model in through:
            self.assertTrue(dbwait.is_essential(model), model._meta.db_table)

    def test_user_and_token_are_essential(self):
        """Token auth is the first thing every request touches."""
        from django.contrib.auth import get_user_model
        from rest_framework.authtoken.models import Token

        self.assertTrue(dbwait.is_essential(get_user_model()))
        self.assertTrue(dbwait.is_essential(Token))

    def test_admin_and_session_models_are_not_essential(self):
        """They cost the Django admin, which the read-only pass gives up anyway."""
        from django.contrib.admin.models import LogEntry
        from django.contrib.sessions.models import Session

        self.assertFalse(dbwait.is_essential(LogEntry))
        self.assertFalse(dbwait.is_essential(Session))


class RequiredTablesTests(SimpleTestCase):
    def test_registry_yields_the_live_table_names_with_their_weight(self):
        tables = dbwait.required_tables()
        self.assertIsNotNone(tables)

        from django.contrib.auth import get_user_model
        from vault.models import Book

        self.assertIs(tables[Book._meta.db_table], True)
        self.assertIs(tables[get_user_model()._meta.db_table], True)

        # The through tables are present and essential -- the point of
        # include_auto_created.
        for field in Book._meta.local_many_to_many:
            self.assertIs(tables[field.remote_field.through._meta.db_table], True)

    def test_installed_extras_are_present_but_not_essential(self):
        tables = dbwait.required_tables()
        from django.contrib.sessions.models import Session

        self.assertIs(tables[Session._meta.db_table], False)


class SharedTableTests(SimpleTestCase):
    """
    Two models, one table. The verdict must be the strongest of them.

    This is not hypothetical: DRF defines Token and TokenProxy on
    authtoken_token, and whichever the app registry yields last used to decide
    the table's fate. Getting it backwards downgraded the table that token
    authentication reads on every request to "not required" -- so a missing
    GRANT on it would have passed this probe and then failed every request,
    which is the exact failure the probe exists to prevent.
    """

    def test_token_table_is_essential_despite_its_proxy(self):
        from rest_framework.authtoken.models import Token, TokenProxy

        self.assertTrue(dbwait.is_essential(Token))
        self.assertFalse(dbwait.is_essential(TokenProxy))
        self.assertIs(dbwait.required_tables()[Token._meta.db_table], True)

    def test_proxy_and_concrete_model_do_share_the_table(self):
        """Guards the premise: if DRF ever splits them, the test above is moot."""
        from rest_framework.authtoken.models import Token, TokenProxy

        self.assertEqual(Token._meta.db_table, TokenProxy._meta.db_table)
