"""
Every compatibility shim in this backend, and nothing else.

The Vue app is in daily production use against the old server, and it expects a
handful of things this backend does not have yet. Rather than scatter stubs with
TODO comments through the serializers and views -- where they would outlive their
own truth and become indistinguishable from real features -- all of them live
here.

**Deleting this file is the end of the migration.** The file is the todo list.

Nothing here should ever grow logic. If a stub needs logic, it has stopped being
a stub and belongs in a real module.

Contents, and what each one is standing in for:

  study_references()
      `question_answers`, `conversations` and `studynotes`, on Book and on every
      section. The `study` app is a later milestone, so there are no references
      to report. **null when the caller did not ask, [] when it did** -- which is
      exactly the old contract for an authenticated reader with none, and makes
      the frontend show no badge. That is true here: there are none.

  articles
      Serialized as a constant [] on FoundIdentity. FindingArticle is deferred by
      decision, not missing by accident, and the frontend types it `any[]` but
      never reads it -- so the key is emitted to keep an old-vs-new payload diff
      clean, and nothing more.

  SearchBlock.of_qa
      **Not a stub -- a silently incomplete answer**, recorded here because that
      is worse than a missing feature. The column exists in production, pointing
      at a study QuestionAnswer, and this backend's model does not carry it. So
      search blocks derived from a reader's own questions are invisible to
      corpus search, and a `qa`-scoped block search cannot be answered at all
      (see tools/corpus/operators.py). Nothing is wrong with the rows; they are
      simply not reachable from here.

  NotMigratedView, NotMigratedReasonView
      A catch-all returning 501 with the path, instead of Django's HTML 404, so
      "this endpoint is not migrated yet" is legible in DevTools rather than
      indistinguishable from a routing mistake. The reason subclass is for the
      routes a staff user will actually press: a button that says "needs the LLM
      worker" has been answered, while one that says "not migrated" has not.

Gone from this file, because the real thing arrived:

  ConstantListField for facet_applications_cascaded
      Replaced by the real cascade in serializers/library.py. The field class
      itself stays -- `articles` still needs it.

  FacetQueryStubView
      Replaced by the real facet-query viewset.
"""

from rest_framework import serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView


def study_references(context, flag):
    """
    One of the three study-reference keys: null if unasked, [] if asked.

    Takes the serializer context and the flag name the view set, so the three
    methods on Book and the three on a section are one line each and all six say
    the same thing.
    """
    return [] if context.get(flag) else None


class ConstantListField(serializers.Field):
    """
    A read-only field that is always the same empty list.

    `get_attribute` returns `[]` rather than None, and that is not incidental:
    DRF's `Serializer.to_representation` checks the attribute for None and emits
    None **without calling the field's own `to_representation`**. A field that
    said None here would serialize as `null`, which is the one value this is
    meant not to be.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("read_only", True)
        super().__init__(**kwargs)

    def get_attribute(self, instance):
        # Never touch the model: there is no attribute behind this.
        return []

    def to_representation(self, value):
        return []


class NotMigratedView(APIView):
    """The generic answer: this path is not here yet."""

    permission_classes = [AllowAny]
    authentication_classes = []

    #: Overridden by NotMigratedReasonView.as_view(reason=...).
    reason = (
        "This endpoint still lives on the old backend. See "
        "Documentation/Planning/BackendMigration.md."
    )

    def _answer(self, request, *args, **kwargs):
        return Response(
            {"error": f"not migrated: {request.path}", "detail": self.reason},
            status=status.HTTP_501_NOT_IMPLEMENTED,
        )

    get = _answer
    post = _answer
    put = _answer
    patch = _answer
    delete = _answer


class NotMigratedReasonView(NotMigratedView):
    """
    The same 501, with a reason the person pressing the button can act on.

    Staff-facing write buttons are the ones that need this: the reason string is
    the whole user experience of a feature that is not here. Requires
    authentication, unlike the catch-all, because these are real routes standing
    in for real staff endpoints -- answering them to anyone would say more about
    the system than a stranger should learn.

    The reason is passed as `as_view(reason=...)`, which Django sets on the
    instance for us: that is why `reason` has to be a class attribute on the
    parent, and it is the whole mechanism.
    """

    permission_classes = [IsAuthenticated]
    authentication_classes = APIView.authentication_classes
