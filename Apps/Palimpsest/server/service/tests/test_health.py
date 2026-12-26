"""
What /api/health/ says about the runner.

One property is worth protecting above the others: **a stack with no runner is a
healthy stack**. `web` is gated on `api` being healthy, so if a missing heartbeat
ever turned the status code red, stopping the runner to save money would take the
site down with it. The runner's state is therefore a field in the body and never
a cause of the 503.
"""

import os
import tempfile
from datetime import datetime, timedelta, timezone

from django.test import TestCase, override_settings

from service.runner import heartbeat


class HealthRunnerReportTests(TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp()
        os.environ["PALIMPSEST_RUNNER_RUN_DIR"] = self.directory
        self.addCleanup(os.environ.pop, "PALIMPSEST_RUNNER_RUN_DIR", None)
        self.path = os.path.join(self.directory, "runner.heartbeat")

    def get(self):
        return self.client.get("/api/health/")

    def test_no_heartbeat_is_healthy_and_says_the_runner_is_not_running(self):
        response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["runner"],
            {"running": False, "last_tick": None, "age_seconds": None, "stale": False},
        )

    def test_a_fresh_heartbeat_reports_the_runner_as_running(self):
        heartbeat.write(self.path)
        runner = self.get().json()["runner"]
        self.assertTrue(runner["running"])
        self.assertFalse(runner["stale"])
        self.assertIsNotNone(runner["last_tick"])
        self.assertLess(runner["age_seconds"], 5)

    def test_a_stale_heartbeat_is_reported_but_does_not_fail_the_check(self):
        heartbeat.write(self.path, now=datetime.now(timezone.utc) - timedelta(hours=3))
        response = self.get()
        self.assertEqual(response.status_code, 200)
        runner = response.json()["runner"]
        self.assertTrue(runner["stale"])
        self.assertFalse(runner["running"])

    @override_settings(PALIMPSEST_REVISION="")
    def test_the_rest_of_the_body_is_unchanged(self):
        body = self.get().json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["backend"], "vault")
        self.assertIn("db_mode", body)
