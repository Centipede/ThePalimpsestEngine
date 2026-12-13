"""
Deciding a candidate: accept, reject, dismiss, and the three in bulk.

Accepting is the only thing in the whole findings feature that sets
`FindingContext.of_identity` from a proposal, so the guards around it are the
point:

  * a group that has meanwhile acquired a **different** identity refuses the
    accept, and the message names who is already there;
  * rejecting keeps the row, because the row is what stops the scan proposing
    the same pair again;
  * dismissing settles the proposal and changes nothing else -- for a group
    already correctly linked by another route, where accept is refused by name
    and rejecting would misstate what happened.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from vault.models import FindingCandidate
from vault.tests import factories
from vault.tools.decisions import (
    accept_candidate,
    bulk_decide_candidates,
    dismiss_candidate,
    pending_candidate_counts,
    reject_candidate,
)


class DecisionTestCase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="curator", password="x"
        )
        self.facet = factories.make_facet()
        self.book = factories.make_book(sections=1)
        self.section = self.book.sections.get(path_full="main.ch1")
        self.identity = factories.make_identity(facet=self.facet)
        self.context, _ = factories.make_finding(
            self.section, self.facet, name="Hyde"
        )
        self.candidate = factories.make_candidate(
            self.identity, self.context, probability=0.91
        )


class AcceptTests(DecisionTestCase):
    def test_accepting_links_the_group_to_the_identity(self):
        result, error = accept_candidate(self.candidate, user=self.user)

        self.assertIsNone(error)
        self.context.refresh_from_db()
        self.assertEqual(self.context.of_identity_id, self.identity.pk)
        self.assertEqual(
            result["candidate"].verdict, FindingCandidate.Verdict.ACCEPTED
        )

    def test_the_decision_records_who_made_it(self):
        result, _ = accept_candidate(self.candidate, user=self.user)
        self.assertIsNotNone(result["candidate"].decided_at)
        self.assertTrue(result["candidate"].decided_by)

    def test_a_group_already_linked_to_someone_else_refuses(self):
        other = factories.make_identity(name="Henry Jekyll", qid="Q999")
        self.context.of_identity = other
        self.context.save(update_fields=["of_identity"])

        result, error = accept_candidate(self.candidate, user=self.user)

        self.assertIsNone(result)
        self.assertIn("Henry Jekyll", error)
        self.context.refresh_from_db()
        self.assertEqual(self.context.of_identity_id, other.pk)

    def test_a_group_already_linked_to_this_identity_accepts(self):
        """Idempotent: the proposal was right, and saying so again is harmless."""
        self.context.of_identity = self.identity
        self.context.save(update_fields=["of_identity"])
        result, error = accept_candidate(self.candidate, user=self.user)
        self.assertIsNone(error)
        self.assertEqual(
            result["candidate"].verdict, FindingCandidate.Verdict.ACCEPTED
        )


class RejectAndDismissTests(DecisionTestCase):
    def test_rejecting_keeps_the_row(self):
        result, error = reject_candidate(self.candidate, user=self.user)
        self.assertIsNone(error)
        self.assertEqual(
            result["candidate"].verdict, FindingCandidate.Verdict.REJECTED
        )
        self.assertTrue(FindingCandidate.objects.filter(pk=self.candidate.pk).exists())

    def test_rejecting_does_not_touch_the_group(self):
        reject_candidate(self.candidate, user=self.user)
        self.context.refresh_from_db()
        self.assertIsNone(self.context.of_identity_id)

    def test_dismissing_settles_the_proposal_and_links_nothing(self):
        result, error = dismiss_candidate(self.candidate, user=self.user)
        self.assertIsNone(error)
        self.assertEqual(
            result["candidate"].verdict, FindingCandidate.Verdict.DISMISSED
        )
        self.context.refresh_from_db()
        self.assertIsNone(self.context.of_identity_id)


class BulkTests(DecisionTestCase):
    def setUp(self):
        super().setUp()
        self.second_context, _ = factories.make_finding(
            self.section,
            self.facet,
            name="Mr H",
            content=list(self.section.contents.all())[1],
        )
        self.second = factories.make_candidate(
            self.identity, self.second_context, probability=0.6
        )

    def test_several_are_decided_at_once(self):
        result, error = bulk_decide_candidates(
            [self.candidate.pk, self.second.pk], "accepted", user=self.user
        )
        self.assertIsNone(error)
        self.assertEqual(sorted(result["decided_ids"]), sorted([self.candidate.pk, self.second.pk]))
        self.assertEqual(result["failed"], {})

    def test_one_refusal_does_not_undo_the_others(self):
        """
        The point of the feature is ten chapters in one go, so each is decided
        on its own and `failed` says which did not go through and why.
        """
        other = factories.make_identity(name="Henry Jekyll", qid="Q999")
        self.second_context.of_identity = other
        self.second_context.save(update_fields=["of_identity"])

        result, error = bulk_decide_candidates(
            [self.candidate.pk, self.second.pk], "accepted", user=self.user
        )

        self.assertIsNone(error)
        self.assertEqual(result["decided_ids"], [self.candidate.pk])
        self.assertIn(self.second.pk, result["failed"])
        self.context.refresh_from_db()
        self.assertEqual(self.context.of_identity_id, self.identity.pk)

    def test_an_unknown_verdict_is_refused_before_anything_is_decided(self):
        result, error = bulk_decide_candidates(
            [self.candidate.pk], "maybe", user=self.user
        )
        self.assertIsNone(result)
        self.assertIsNotNone(error)
        self.candidate.refresh_from_db()
        self.assertEqual(self.candidate.verdict, FindingCandidate.Verdict.PENDING)


class CandidateCountTests(DecisionTestCase):
    def test_the_chip_counts_are_computed_for_a_whole_page_at_once(self):
        """
        One aggregate query for a page of unidentified groups, however many
        there are. The alternative -- counting inside the context serializer --
        is one query per grouped finding in the chapter.
        """
        with self.assertNumQueries(1):
            counts = pending_candidate_counts([self.context])

        self.assertEqual(counts[self.context.pk]["compared"], 1)
        self.assertEqual(counts[self.context.pk]["triage"], 0)
        # An unidentified group is counted by itself: the question is "which
        # identities are proposed for this group".
        self.assertEqual(counts[self.context.pk]["basis"], "context")

    def test_a_bigger_page_costs_the_same(self):
        """The property, rather than the number: bounded, not per row."""
        blocks = list(self.section.contents.all())
        more = [self.context]
        for index, block in enumerate(blocks):
            group, _ = factories.make_finding(
                self.section, self.facet, name=f"Someone {index}", content=block
            )
            factories.make_candidate(self.identity, group)
            more.append(group)

        self.assertGreater(len(more), 2)
        with self.assertNumQueries(1):
            counts = pending_candidate_counts(more)
        self.assertEqual(len(counts), len(more))

    def test_both_kinds_of_question_on_one_page_cost_two_queries(self):
        """
        An identified group is counted by its identity across the whole corpus,
        an unidentified one by itself -- genuinely different questions, so a page
        holding both asks both.
        """
        identified, _ = factories.make_finding(
            self.section,
            self.facet,
            name="Edward Hyde",
            identity=self.identity,
            content=list(self.section.contents.all())[1],
        )
        with self.assertNumQueries(2):
            counts = pending_candidate_counts([self.context, identified])
        self.assertEqual(counts[identified.pk]["basis"], "identity")
        self.assertEqual(counts[self.context.pk]["basis"], "context")

    def test_no_groups_costs_no_queries(self):
        with self.assertNumQueries(0):
            self.assertEqual(pending_candidate_counts([]), {})

    def test_a_decided_proposal_is_not_pending(self):
        reject_candidate(self.candidate, user=self.user)
        counts = pending_candidate_counts([self.context])
        entry = counts.get(self.context.pk)
        self.assertTrue(entry is None or entry["compared"] == 0)
