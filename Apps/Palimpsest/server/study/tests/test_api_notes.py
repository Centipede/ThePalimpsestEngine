"""
Study notes: the endpoints the reading screens use.

Each test names the thing in the Vue app that depends on what it checks, because
the frontend is in production use and a key that moves is a frontend bug, not a
test failure.
"""

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient, APITestCase

from study.models import StudyNote, StudyNoteRef
from study.tests import factories
from vault.tests import factories as library


class StudyAPITestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="reader", password="x")
        cls.other = get_user_model().objects.create_user(username="other", password="x")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)


class NoteListTests(StudyAPITestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.book = library.make_book(sections=2)
        cls.section = cls.book.sections.get(path_full="main.ch1")
        cls.note = factories.make_note(cls.user)
        factories.make_note_ref(cls.note, section=cls.section)

    def test_an_anonymous_request_is_refused(self):
        self.assertEqual(APIClient().get(reverse("studynote-list")).status_code, 401)

    def test_the_list_is_a_bare_array(self):
        """
        StudyNoteListView.vue assigns the response straight to its list. A
        {count, results} envelope would render nothing.
        """
        payload = self.client.get(reverse("studynote-list")).json()
        self.assertIsInstance(payload, list)

    def test_a_note_carries_its_references(self):
        payload = self.client.get(reverse("studynote-list")).json()
        self.assertEqual(len(payload), 1)
        self.assertEqual(len(payload[0]["references"]), 1)
        self.assertEqual(payload[0]["references"][0]["in_section_pf"], "main.ch1")

    def test_another_readers_notes_are_not_listed(self):
        factories.make_note(self.other, title="Not mine")
        titles = [note["title"] for note in self.client.get(reverse("studynote-list")).json()]
        self.assertEqual(titles, [self.note.title])

    def test_another_readers_note_is_a_404_by_id(self):
        """Scoping in get_queryset, so it covers retrieve and not only list."""
        theirs = factories.make_note(self.other)
        url = reverse("studynote-detail", kwargs={"pk": theirs.pk})
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_the_section_filter_narrows_to_that_chapter(self):
        """
        SectionNoteView.vue asks for the notes of one section of one book.
        """
        elsewhere = factories.make_note(self.user, title="Elsewhere")
        factories.make_note_ref(
            elsewhere, section=self.book.sections.get(path_full="main.ch2")
        )

        payload = self.client.get(
            reverse("studynote-list"),
            {"in_book_mn": self.book.machine_name, "in_section_pf": "main.ch1"},
        ).json()

        self.assertEqual([note["title"] for note in payload], [self.note.title])

    def test_both_halves_have_to_match_on_the_same_reference(self):
        """
        The property SectionNoteView.vue's comment relies on, and the one that
        tells a single `filter(book, section)` apart from `filter(book)`
        `.filter(section)` -- which look identical until a note has two
        references.

        Here is such a note: one reference in the right book but the wrong
        chapter, one in the right chapter but the wrong book. Chained filters
        would let each lookup find its own row and report the note as belonging
        to a section it says nothing about.

        The references are built by hand because no real pairing produces a
        mismatched coordinate; the factory derives one from the other.
        """
        split = factories.make_note(self.user, title="Split")
        StudyNoteRef.objects.create(
            of_studynote=split, in_book_mn=self.book.machine_name,
            in_section_pf="main.ch2",
        )
        StudyNoteRef.objects.create(
            of_studynote=split, in_book_mn="another-book",
            in_section_pf="main.ch1",
        )

        payload = self.client.get(
            reverse("studynote-list"),
            {"in_book_mn": self.book.machine_name, "in_section_pf": "main.ch1"},
        ).json()

        self.assertEqual([note["title"] for note in payload], [self.note.title])

    def test_a_note_with_two_references_to_one_section_appears_once(self):
        """Without distinct() the join multiplies the note out."""
        factories.make_note_ref(self.note, section=self.section, order_key=1)

        payload = self.client.get(
            reverse("studynote-list"), {"in_section_pf": "main.ch1"}
        ).json()

        self.assertEqual(len(payload), 1)


class NoteWriteTests(StudyAPITestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.book = library.make_book(sections=2)
        cls.section = cls.book.sections.get(path_full="main.ch1")

    def test_a_new_note_belongs_to_the_reader_who_made_it(self):
        response = self.client.post(
            reverse("studynote-list"),
            {"title": "New note", "content_md": "Body"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(StudyNote.objects.get(title="New note").owned_by, self.user)

    def test_owned_by_in_the_body_is_ignored(self):
        """
        A client must not be able to hand its note to someone else. The old
        server's '__all__' serializer allowed exactly that.
        """
        response = self.client.post(
            reverse("studynote-list"),
            {"title": "Mine", "owned_by": self.other.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(StudyNote.objects.get(title="Mine").owned_by, self.user)

    def test_owned_by_is_still_in_the_payload(self):
        """Read-only, not removed: a payload diff would show a missing key."""
        note = factories.make_note(self.user)
        payload = self.client.get(
            reverse("studynote-detail", kwargs={"pk": note.pk})
        ).json()
        self.assertEqual(payload["owned_by"], self.user.pk)

    def test_the_body_can_be_patched(self):
        """StudyNoteWorkspace.vue saves the markdown this way."""
        note = factories.make_note(self.user)
        response = self.client.patch(
            reverse("studynote-detail", kwargs={"pk": note.pk}),
            {"content_md": "Rewritten"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        note.refresh_from_db()
        self.assertEqual(note.content_md, "Rewritten")

    def test_patching_a_title_leaves_the_references_alone(self):
        """
        The one that bites: WorkspaceHeader.vue PATCHes {title} and nothing
        else. Reading an absent `references` key as an empty list would delete
        every reference the note had.
        """
        note = factories.make_note(self.user)
        factories.make_note_ref(note, section=self.section)

        self.client.patch(
            reverse("studynote-detail", kwargs={"pk": note.pk}),
            {"title": "Renamed"},
            format="json",
        )

        self.assertEqual(note.references.count(), 1)

    def test_an_empty_reference_list_does_clear_them(self):
        """The other half of the same contract: [] means none, and is obeyed."""
        note = factories.make_note(self.user)
        factories.make_note_ref(note, section=self.section)

        self.client.patch(
            reverse("studynote-detail", kwargs={"pk": note.pk}),
            {"references": []},
            format="json",
        )

        self.assertEqual(note.references.count(), 0)

    def test_a_submitted_list_updates_keeps_and_deletes_in_one_call(self):
        """
        WorkspaceHeader.vue's handleReferenceAction sends the whole list back.
        An entry with an id is the stored one updated; one without is new; one
        left out is gone.
        """
        note = factories.make_note(self.user)
        kept = factories.make_note_ref(note, section=self.section, order_key=0)
        dropped = factories.make_note_ref(note, book=self.book, order_key=1)

        response = self.client.patch(
            reverse("studynote-detail", kwargs={"pk": note.pk}),
            {
                "references": [
                    {"id": kept.pk, "is_pinned": True, "in_book_mn": "test-book"},
                    {"in_book_mn": "test-book", "in_section_pf": "main.ch2"},
                ]
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        kept.refresh_from_db()
        self.assertTrue(kept.is_pinned)
        self.assertFalse(StudyNoteRef.objects.filter(pk=dropped.pk).exists())
        self.assertEqual(note.references.count(), 2)

    def test_a_note_can_be_deleted(self):
        note = factories.make_note(self.user)
        url = reverse("studynote-detail", kwargs={"pk": note.pk})
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertFalse(StudyNote.objects.filter(pk=note.pk).exists())


class NoteReferenceRouteTests(StudyAPITestCase):
    """The one nested route, spelled out by hand in study/urls.py."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.book = library.make_book(sections=2)
        cls.section = cls.book.sections.get(path_full="main.ch1")
        cls.note = factories.make_note(cls.user)

    def list_url(self, note=None):
        return reverse(
            "studynote-references-list",
            kwargs={"studynote_pk": (note or self.note).pk},
        )

    def detail_url(self, ref, note=None):
        return reverse(
            "studynote-references-detail",
            kwargs={"studynote_pk": (note or self.note).pk, "pk": ref.pk},
        )

    def test_a_reference_is_created_under_its_note(self):
        """SectionNoteView.vue posts here right after creating a note."""
        response = self.client.post(
            self.list_url(),
            {
                "in_book": self.book.pk,
                "in_book_mn": self.book.machine_name,
                "in_section": self.section.pk,
                "in_section_pf": "main.ch1",
                "is_pinned": True,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.note.references.count(), 1)

    def test_the_parent_comes_from_the_url_not_the_body(self):
        theirs = factories.make_note(self.other)
        response = self.client.post(
            self.list_url(),
            {"of_studynote": theirs.pk, "in_book_mn": self.book.machine_name},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(theirs.references.count(), 0)
        self.assertEqual(self.note.references.count(), 1)

    def test_a_reference_can_be_pinned(self):
        """WorkspaceHeader.vue's togglePin, for a note."""
        ref = factories.make_note_ref(self.note, section=self.section)
        response = self.client.patch(
            self.detail_url(ref), {"is_pinned": True}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        ref.refresh_from_db()
        self.assertTrue(ref.is_pinned)

    def test_a_reference_can_be_deleted(self):
        ref = factories.make_note_ref(self.note, section=self.section)
        self.assertEqual(self.client.delete(self.detail_url(ref)).status_code, 204)

    def test_another_readers_note_yields_nothing(self):
        theirs = factories.make_note(self.other)
        ref = factories.make_note_ref(theirs, section=self.section)
        self.assertEqual(self.client.get(self.list_url(theirs)).json(), [])
        self.assertEqual(
            self.client.get(self.detail_url(ref, note=theirs)).status_code, 404
        )

    def test_the_title_is_null_unless_asked_for(self):
        """
        The old contract: the key is always present, and null unless
        ?ref_title=1 put the parent's title there. Null, never absent -- a
        payload diff would show the difference.
        """
        ref = factories.make_note_ref(self.note, section=self.section)
        payload = self.client.get(self.detail_url(ref)).json()
        self.assertIn("title", payload)
        self.assertIsNone(payload["title"])
