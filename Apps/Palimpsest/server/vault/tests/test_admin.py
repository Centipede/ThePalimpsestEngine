"""
Smoke tests for the Django admin: every registered changelist renders.

`manage.py check` already validates the declarations -- that every name in
`list_display`, `list_filter`, `raw_id_fields` and `list_select_related` exists
and is of a usable kind. What it cannot see is a changelist that raises while
rendering, and there is one way these models invite that: a `__str__` that
assumes a nullable FK.

`BackgroundTask.in_book`, `BackgroundJob.in_section` and
`FindingOccurrence.of_context` are all nullable, and the first two are read by
`__str__`. A row with any of them unset is ordinary -- a task created before its
book was chosen, a job not yet scoped to a section -- and on the old server that
combination took the admin down. So each changelist is loaded here with such a
row present, which is the case that actually breaks.
"""

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from vault.models import BackgroundJob, BackgroundTask
from vault.tests import factories


class AdminChangelistTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_superuser(
            username="admintest", email="", password="not-a-real-password"
        )
        made = factories.make_library(books=1)
        book = made["books"][0]
        section = book.sections.get(path_id="ch1")

        # The awkward rows, on purpose. See the module docstring.
        bare = BackgroundTask.objects.create(
            goal=BackgroundTask.Goal.GATHER_INFO, language_target="en"
        )
        BackgroundJob.objects.create(of_task=bare)
        BackgroundTask.objects.create(
            goal=BackgroundTask.Goal.MATCH_IDENTITY,
            language_target="en",
            in_book=book,
            for_identity=made["identity"],
        )
        factories.make_search_block(section)
        factories.make_manifest(section, facets=["people"])

    def setUp(self):
        self.client.force_login(self.staff)

    def test_every_registered_changelist_answers_200(self):
        for model in admin.site._registry:
            if model._meta.app_label != "vault":
                continue
            url = reverse(
                f"admin:{model._meta.app_label}_{model._meta.model_name}_changelist"
            )
            with self.subTest(model=model.__name__):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200, url)

    def test_every_registered_add_form_answers_200(self):
        """
        The add form is where a bad `raw_id_fields` or `filter_horizontal` shows
        up, because that is when the widgets are actually built.
        """
        for model in admin.site._registry:
            if model._meta.app_label != "vault":
                continue
            url = reverse(f"admin:{model._meta.app_label}_{model._meta.model_name}_add")
            with self.subTest(model=model.__name__):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200, url)

    def test_a_task_with_no_book_renders_in_the_changelist(self):
        """
        The specific regression: `__str__` falling back instead of raising on a
        task whose `in_book` is NULL, and on its job's NULL `in_section`.
        """
        bare = BackgroundTask.objects.get(goal=BackgroundTask.Goal.GATHER_INFO)
        self.assertEqual(str(bare), f"Gather-Info: task {bare.pk}")

        job = bare.jobs.get()
        self.assertEqual(str(job), f"Gather-Info: job {job.pk}")

        response = self.client.get(reverse("admin:vault_backgroundtask_changelist"))
        self.assertContains(response, f"task {bare.pk}")

    def test_a_tasks_jobs_are_shown_but_not_editable(self):
        """
        The inline is read-only because a job's JSON columns are cursors a
        running worker advances, and this backend is not that worker.
        """
        task = BackgroundTask.objects.exclude(in_book=None).get()
        response = self.client.get(
            reverse("admin:vault_backgroundtask_change", args=[task.pk])
        )
        self.assertEqual(response.status_code, 200)

        inline = next(
            formset
            for formset in response.context["inline_admin_formsets"]
            if formset.formset.model is BackgroundJob
        )
        self.assertFalse(inline.has_add_permission)
        self.assertFalse(inline.has_change_permission)
        # And the thing that actually prevents a write, independently of the
        # permission: every field in the inline is declared read-only.
        self.assertEqual(
            set(inline.opts.readonly_fields), set(inline.opts.fields)
        )
