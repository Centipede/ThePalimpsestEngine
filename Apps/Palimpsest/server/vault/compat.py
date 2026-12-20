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

      `QuestionAnswer` now exists in `study`, and that is **not** a reason to add
      the column back: decided December 2026. The dependency arrow points one
      way, `study` to `vault`, and a foreign key from a library table into a
      reader's table is what entangled the two apps in the first place. Reaching
      that material again wants the study side asking the library for the blocks
      it owns -- a request across the boundary, not a column pointing back over
      it. Until that exists, this paragraph is the honest statement of the gap.

  NotMigratedView, NotMigratedReasonView
      A catch-all returning 501 with the path, instead of Django's HTML 404, so
      "this endpoint is not migrated yet" is legible in DevTools rather than
      indistinguishable from a routing mistake. The reason subclass is for the
      routes a staff user will actually press: a button that says "needs the LLM
      worker" has been answered, while one that says "not migrated" has not.

      The catch-all also re-implements the appended trailing slash, which it is
      itself the reason Django stops doing: the slash is appended by noticing
      that a path did not resolve, and a catch-all makes every path resolve. So
      mounting one quietly switches `APPEND_SLASH` off for the whole prefix.
      This is a stub acquiring logic, which the note above forbids -- the
      exception is deliberate, because the logic exists only to undo an effect
      the stub itself causes, and it goes when the stub does.

Gone from this file, because the real thing arrived:

  ConstantListField for facet_applications_cascaded
      Replaced by the real cascade in serializers/library.py. The field class
      itself stays -- `articles` still needs it.

  FacetQueryStubView
      Replaced by the real facet-query viewset.

  study_references()
      Stood in for `question_answers`, `conversations` and `studynotes` on Book
      and on every section while the `study` app did not exist. It does now, so
      those keys report the reader's real notes, conversations and questions --
      see vault/studyrefs.py, which is where the null/list contract this used to
      fake is now honoured for real.
"""

from django.conf import settings
from django.http import HttpResponsePermanentRedirect
from django.urls import Resolver404, resolve
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView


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
    """
    The generic answer: this path is not here yet.

    It also has to put back a redirect it takes away. Django appends a missing
    trailing slash by noticing that a path **did not resolve** and that the
    slashed one does -- and a catch-all makes everything resolve, so mounting
    one silently switches `APPEND_SLASH` off for the whole prefix. The frontend
    has exactly one call that relies on it (`stores/annotations.ts` asks for
    `annotation/purpose`, and the router's route has the slash), and it got this
    501 instead of the highlighter palette. Nothing about the message would have
    pointed at the cause.

    So the catch-all answers the redirect itself, which is both the fix and the
    right place for it: the view that suppressed the behaviour is the one that
    knows it did.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    #: Overridden by NotMigratedReasonView.as_view(reason=...).
    reason = (
        "This endpoint still lives on the old backend. See "
        "Documentation/Planning/BackendMigration.md."
    )

    def _slashed(self, request):
        """The redirect Django would have issued, or None."""
        if not settings.APPEND_SLASH or request.path_info.endswith("/"):
            return None
        if not self._really_resolves(f"{request.path_info}/", request):
            return None
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            # Django redirects these too, and the body is lost on the way --
            # a 301 is read as "repeat this as a GET". Refusing instead, with a
            # reason that names the slash, turns a vanished POST into a
            # readable one-line fix.
            return Response(
                {
                    "error": f"not migrated: {request.path}",
                    "detail": (
                        f"This path exists as {request.path_info}/ -- with a "
                        f"trailing slash. A {request.method} cannot be "
                        "redirected there without losing its body, so add the "
                        "slash at the call site."
                    ),
                },
                status=status.HTTP_501_NOT_IMPLEMENTED,
            )
        query = request.META.get("QUERY_STRING", "")
        return HttpResponsePermanentRedirect(
            f"{request.path_info}/" + (f"?{query}" if query else "")
        )

    @staticmethod
    def _really_resolves(path, request):
        """
        Whether `path` reaches something other than this catch-all.

        `django.urls.is_valid_path` is the obvious tool and the wrong one: the
        catch-all matches the slashed path too, so it would call every path
        valid and redirect `/api/study/nonsense` to `/api/study/nonsense/`
        before answering the same 501 one request later -- with a *permanent*
        redirect, which a browser then caches.

        `NotMigratedReasonView` is excluded from the test deliberately. Those
        are real routes standing in for real endpoints, and a client that asks
        for one without the slash should be sent to the version that explains
        itself rather than to the generic refusal.
        """
        try:
            match = resolve(path, getattr(request, "urlconf", None))
        except Resolver404:
            return False
        return getattr(match.func, "cls", None) is not NotMigratedView

    def _answer(self, request, *args, **kwargs):
        instead = self._slashed(request)
        if instead is not None:
            return instead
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
