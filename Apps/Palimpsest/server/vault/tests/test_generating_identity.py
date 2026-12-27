"""
The three layers of identity matching that cost money -- none of it spent here.

Every answer is stubbed through `service/tests/provider.py`, and
`NoProviderCalls` makes building a client raise, so a test that forgets to stub
one fails loudly instead of quietly sending a request.

What is worth asserting is not that a prompt was composed. It is the three
judgements this module makes on a model's behalf:

  * a refused triage question is **undecided**, never a rejection;
  * a triage score below the keep threshold is written down as rejected rather
    than left out, so the context is not paid for again on the next pass;
  * a comparison that says "not the same" but scores high is read
    conservatively, because a contradiction must not reach a person as a
    proposal.
"""

from unittest import mock

from django.test import TestCase

from service import answering
from service.tests.provider import WITH_KEY, Asked, NoProviderCalls
from vault.models import FindingCandidate
from vault.tests import factories
from vault.tools.generating import identity as generating


@WITH_KEY
class IdentityGeneratingTestCase(NoProviderCalls, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.facet = factories.make_facet()
        cls.book = factories.make_book(sections=3)
        cls.section = cls.book.sections.get(path_full="main.ch1")
        cls.identity = factories.make_identity(facet=cls.facet, dossier=True)

    def a_context(self, name="Mr Hyde", section=None):
        context, _ = factories.make_finding(
            section or self.section, self.facet, name=name
        )
        return context


class DossierTests(IdentityGeneratingTestCase):
    def test_a_dossier_with_nothing_behind_it_is_an_error(self):
        # Matching against an empty dossier is worse than not matching: every
        # answer it produced would be about nothing.
        bare = factories.make_identity(name="Nobody", qid="Q0", facet=self.facet)
        result, error = generating.build_dossier(bare)
        self.assertIsNone(result)
        self.assertIn("Nothing known about", error)

    def test_the_corpus_half_is_written_from_linked_occurrences(self):
        factories.make_finding(
            self.section, self.facet, name="Hyde", identity=self.identity
        )
        asked = Asked(answer="Hyde, in brief: a man of the harbour.")
        with mock.patch.object(answering, "answer_question", asked.question_asked):
            result, error = generating.build_dossier(self.identity, force=True)

        self.assertIsNone(error)
        self.assertTrue(result["corpus"])
        self.identity.refresh_from_db()
        self.assertEqual(
            self.identity.llm_corpus, "Hyde, in brief: a man of the harbour."
        )
        self.assertEqual(self.identity.dossier_info["corpus_occurrence_count"], 1)
        self.assertIsNotNone(self.identity.dossier_built_at)

    def test_the_occurrence_count_is_what_makes_a_dossier_stale_later(self):
        factories.make_finding(
            self.section, self.facet, name="Hyde", identity=self.identity
        )
        asked = Asked(answer="A briefing.")
        with mock.patch.object(answering, "answer_question", asked.question_asked):
            generating.build_dossier(self.identity, force=True)

        self.identity.refresh_from_db()
        self.assertFalse(generating.corpus_is_stale(self.identity, 1))
        # Half as many again is the threshold, so two is behind.
        self.assertTrue(generating.corpus_is_stale(self.identity, 2))

    def test_a_wikipedia_failure_is_recorded_and_does_not_lose_the_corpus_half(self):
        self.identity.wikipedia_url = "https://en.wikipedia.org/wiki/Edward_Hyde"
        self.identity.save(update_fields=["wikipedia_url"])
        factories.make_finding(
            self.section, self.facet, name="Hyde", identity=self.identity
        )

        asked = Asked(answer="A briefing.")
        with mock.patch.object(
            generating.wikipedia, "plaintext", return_value=(None, "Wikipedia is down")
        ), mock.patch.object(answering, "answer_question", asked.question_asked):
            result, error = generating.build_dossier(self.identity, force=True)

        self.assertIsNone(error)
        self.assertFalse(result["wikipedia"])
        self.assertTrue(result["corpus"])
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.dossier_info["wikipedia_error"], "Wikipedia is down")

    def test_a_url_that_is_not_an_article_is_said_so_rather_than_fetched(self):
        self.identity.wikipedia_url = "https://en.wikipedia.org/"
        self.identity.save(update_fields=["wikipedia_url"])
        factories.make_finding(
            self.section, self.facet, name="Hyde", identity=self.identity
        )
        asked = Asked(answer="A briefing.")
        with mock.patch.object(answering, "answer_question", asked.question_asked):
            generating.build_dossier(self.identity, force=True)
        self.identity.refresh_from_db()
        self.assertIn("Not an article URL", self.identity.dossier_info["wikipedia_error"])


class TriageTests(IdentityGeneratingTestCase):
    def test_an_empty_batch_asks_nothing(self):
        result, error = generating.triage_contexts(self.identity, [])
        self.assertIsNone(error)
        self.assertEqual(result, {"decided": {}, "refused": []})

    def test_an_identity_without_a_dossier_is_refused(self):
        bare = factories.make_identity(name="Nobody", qid="Q0", facet=self.facet)
        result, error = generating.triage_contexts(bare, [self.a_context()])
        self.assertIsNone(result)
        self.assertIn("no dossier", error)

    def test_every_context_rides_on_one_call(self):
        contexts = [self.a_context(name=f"Person {index}") for index in range(4)]
        asked = Asked(probabilities={f"c{c.pk}": 0.9 for c in contexts})
        with mock.patch.object(answering, "decide", asked.decided):
            result, error = generating.triage_contexts(self.identity, contexts)

        self.assertIsNone(error)
        self.assertEqual(asked.calls, 1)
        self.assertEqual(len(asked.questions), 4)
        self.assertEqual(set(result["decided"]), {c.pk for c in contexts})

    def test_the_dossier_is_the_cache_key_and_not_the_batch(self):
        # The dossier is what the provider caches, and it is the same dossier for
        # every batch of this scan.
        contexts = [self.a_context()]
        asked = Asked(probabilities={f"c{contexts[0].pk}": 0.9})
        with mock.patch.object(answering, "decide", asked.decided):
            generating.triage_contexts(self.identity, contexts)
        self.assertEqual(asked.cache_key, f"dossier-{self.identity.pk}")

    def test_a_refused_question_is_undecided_and_not_a_rejection(self):
        answered = self.a_context(name="Answered")
        refused = self.a_context(name="Refused")
        asked = Asked(probabilities={f"c{answered.pk}": 0.8})
        with mock.patch.object(answering, "decide", asked.decided):
            result, _ = generating.triage_contexts(
                self.identity, [answered, refused]
            )

        self.assertEqual(result["decided"], {answered.pk: 0.8})
        self.assertEqual(result["refused"], [refused.pk])

    def test_a_provider_outage_is_a_message_and_consumes_nothing(self):
        context = self.a_context()
        with mock.patch.object(
            answering, "decide", side_effect=RuntimeError("connection reset")
        ):
            result, error = generating.triage_contexts(self.identity, [context])
        self.assertIsNone(result)
        self.assertIn("connection reset", error)
        self.assertFalse(FindingCandidate.objects.exists())


class RecordingTests(IdentityGeneratingTestCase):
    def test_a_keeper_is_written_as_pending(self):
        context = self.a_context()
        outcome = generating.record_triage_results(
            self.identity, [context], {context.pk: 0.9}
        )
        self.assertEqual(len(outcome["kept"]), 1)
        candidate = FindingCandidate.objects.get()
        self.assertEqual(candidate.verdict, FindingCandidate.Verdict.PENDING)
        self.assertEqual(candidate.stage, FindingCandidate.Stage.TRIAGE)
        self.assertAlmostEqual(candidate.triage_probability, 0.9, places=3)

    def test_a_low_score_is_written_down_rather_than_left_out(self):
        # The row is what stops the context being proposed, and paid for, on
        # every later pass.
        context = self.a_context()
        outcome = generating.record_triage_results(
            self.identity, [context], {context.pk: 0.01}
        )
        self.assertEqual(len(outcome["rejected"]), 1)
        self.assertEqual(
            FindingCandidate.objects.get().verdict, FindingCandidate.Verdict.REJECTED
        )

    def test_recording_twice_keeps_one_row(self):
        context = self.a_context()
        generating.record_triage_results(self.identity, [context], {context.pk: 0.9})
        generating.record_triage_results(self.identity, [context], {context.pk: 0.4})
        self.assertEqual(FindingCandidate.objects.count(), 1)
        self.assertAlmostEqual(
            FindingCandidate.objects.get().triage_probability, 0.4, places=3
        )


class ComparisonTests(IdentityGeneratingTestCase):
    def a_candidate(self, probability=0.8):
        context = self.a_context()
        return factories.make_candidate(
            self.identity, context, triage_probability=probability
        )

    def test_a_confident_match_is_proposed(self):
        candidate = self.a_candidate()
        asked = Asked(
            fields={
                "same_entity": True,
                "probability": 0.91,
                "reasoning": "The dates and the harbour agree.",
                "decisive_quotes": ["arrived on the fourth morning"],
            }
        )
        with mock.patch.object(answering, "answer_object", asked.object_asked):
            result, error = generating.compare_candidate(candidate)

        self.assertIsNone(error)
        candidate.refresh_from_db()
        self.assertEqual(candidate.verdict, FindingCandidate.Verdict.PENDING)
        self.assertEqual(candidate.stage, FindingCandidate.Stage.COMPARED)
        self.assertAlmostEqual(candidate.probability, 0.91, places=3)
        self.assertEqual(candidate.reasoning, "The dates and the harbour agree.")
        self.assertEqual(
            candidate.evidence["decisive_quotes"], ["arrived on the fourth morning"]
        )

    def test_a_contradiction_is_read_conservatively(self):
        # "Not the same" with a high number is a model arguing with itself. It
        # must not reach a person as a proposal.
        candidate = self.a_candidate()
        asked = Asked(
            fields={
                "same_entity": False,
                "probability": 0.95,
                "reasoning": "A nephew of the same name.",
                "decisive_quotes": [],
            }
        )
        with mock.patch.object(answering, "answer_object", asked.object_asked):
            generating.compare_candidate(candidate)

        candidate.refresh_from_db()
        self.assertEqual(candidate.verdict, FindingCandidate.Verdict.REJECTED)
        self.assertAlmostEqual(candidate.probability, 0.95, places=3)

    def test_a_low_probability_is_not_proposed_either(self):
        candidate = self.a_candidate()
        asked = Asked(
            fields={
                "same_entity": True,
                "probability": 0.2,
                "reasoning": "Too little to tell.",
                "decisive_quotes": [],
            }
        )
        with mock.patch.object(answering, "answer_object", asked.object_asked):
            generating.compare_candidate(candidate)
        candidate.refresh_from_db()
        self.assertEqual(candidate.verdict, FindingCandidate.Verdict.REJECTED)

    def test_a_probability_outside_the_range_is_clamped(self):
        candidate = self.a_candidate()
        asked = Asked(
            fields={
                "same_entity": True,
                "probability": 7.0,
                "reasoning": "Certain.",
                "decisive_quotes": [],
            }
        )
        with mock.patch.object(answering, "answer_object", asked.object_asked):
            generating.compare_candidate(candidate)
        candidate.refresh_from_db()
        self.assertAlmostEqual(candidate.probability, 1.0, places=3)

    def test_an_empty_context_is_rejected_rather_than_asked_about(self):
        context = self.a_context()
        context.occurrences.all().delete()
        candidate = factories.make_candidate(self.identity, context)
        # No stub: reaching a provider here would be the bug.
        result, error = generating.compare_candidate(candidate)
        self.assertIsNone(error)
        self.assertEqual(result["skipped"], "no occurrences")
        candidate.refresh_from_db()
        self.assertEqual(candidate.verdict, FindingCandidate.Verdict.REJECTED)

    def test_an_unusable_answer_is_a_message_and_changes_nothing(self):
        candidate = self.a_candidate()
        with mock.patch.object(
            answering,
            "answer_object",
            side_effect=answering.AnswerNotUnderstood("not JSON"),
        ):
            result, error = generating.compare_candidate(candidate)
        self.assertIsNone(result)
        self.assertIn("unusable", error)
        candidate.refresh_from_db()
        self.assertEqual(candidate.stage, FindingCandidate.Stage.TRIAGE)
