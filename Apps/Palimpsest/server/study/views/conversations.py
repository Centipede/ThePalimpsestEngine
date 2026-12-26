"""
Conversations, turns and references.

Reading, renaming, editing a caption, pinning a reference and deleting the lot
are plain viewset work. **Four operations here call a language model**, and they
are the four that used to be 501 routes in urls.py: continuing a conversation,
condensing its context, and writing the two captions for a turn.

Three shapes of answer, and the distinction is worth keeping straight:

  * **501** -- no provider key in this container. Not an error in the request:
    it is the ordinary state of a checkout nobody gave a key to, and the reason
    string is the same sentence the 501 routes carried.
  * **502** -- the provider answered, and not in the shape that was asked for.
    Only the two caption writers can fail this way, because only they need named
    fields back.
  * **400** -- the request itself. A turn with no question; condensing a
    conversation that has no material to condense.

The prompts are not here. They are in `study/tools/summaries.py`, which is the
part worth reading and tuning; a view should be about requests.
"""

from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet

from service import answering
from study.models import Conversation, ConversationRef, ConversationTurn
from study.serializers import (
    ConversationRefSerializer,
    ConversationSerializer,
    ConversationTurnSerializer,
)
from study.tools import summaries

#: What a reader is told when this container has no provider key. One sentence
#: per operation, because "needs a model" and "is not migrated" are different
#: news and only one of them has been answered.
NEEDS_MODEL_FOR_TURN = (
    "Adding a turn needs a language model to answer it, and this backend has no "
    "provider key configured. The conversation and every turn already in it are "
    "fully readable and editable."
)
NEEDS_MODEL_TO_CONDENSE = (
    "Condensing the context needs a language model, and this backend has no "
    "provider key configured. The full context is still there and still used; "
    "only the dense rewrite is unavailable."
)
NEEDS_MODEL_TO_SUMMARIZE = (
    "The caption and the summary are written by a language model, and this "
    "backend has no provider key configured. Both fields can still be typed by "
    "hand and saved."
)


def needs_a_model(reason):
    """501 with the reason, which is the whole experience of pressing a button
    that cannot work."""
    return Response(
        {"error": "not migrated", "detail": reason},
        status=status.HTTP_501_NOT_IMPLEMENTED,
    )


def answered_badly(exc):
    """502: the request was fine, this backend is fine, the upstream was not."""
    return Response(
        {"error": "bad answer", "detail": str(exc)},
        status=status.HTTP_502_BAD_GATEWAY,
    )


class ConversationViewSet(ModelViewSet):
    """/conversation/ and /conversation/<pk>/"""

    serializer_class = ConversationSerializer

    def get_queryset(self):
        return Conversation.objects.filter(
            owned_by=self.request.user
        ).prefetch_related("turns", "references")

    def perform_create(self, serializer):
        serializer.save(owned_by=self.request.user)

    @action(detail=True, methods=["post"], url_path="condense_context")
    def condense_context(self, request, pk=None):
        """
        POST /conversation/<pk>/condense_context/ -> {"context_dense": "..."}

        **`context_full` is never touched.** The dense rewrite is stored beside
        it, and a second condensation is made from the full material again --
        condensing a condensation would lose a little more each time, and the
        reader pressed a button, not asked for a decision.
        """
        conversation = self.get_object()

        # The key check comes before the request is judged, here and in every
        # one of these: with no key nothing can be answered whatever the request
        # said, and a reader whose button cannot work should learn that rather
        # than be told something about their conversation.
        if not answering.available():
            return needs_a_model(NEEDS_MODEL_TO_CONDENSE)

        if not conversation.context_full:
            return Response(
                {"error": "No full context to condense"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        conversation.context_dense = summaries.condense(
            conversation.context_full, model=request.data.get("model")
        )
        conversation.save(update_fields=["context_dense", "updated_at"])
        return Response({"context_dense": conversation.context_dense})


class ConversationTurnCreateView(APIView):
    """
    POST /conversation/<conversation_id>/turns/ -> 201, the turn as it was saved

    Continuing a conversation. The whole of it is replayed to the model -- its
    material, then every turn in order, then the new question -- so the answer
    follows from what came before.

    **The graph is carried forward, not re-evaluated.** `query_latest` is copied
    onto the new turn because that is the material this answer was given, and
    running the graph again could answer from a library that has changed under
    the conversation. A reader who wants different material starts a new one.
    """

    def post(self, request, conversation_id):
        conversation = get_object_or_404(
            Conversation, pk=conversation_id, owned_by=request.user
        )

        # Before the request is judged. See condense_context above.
        if not answering.available():
            return needs_a_model(NEEDS_MODEL_FOR_TURN)

        if conversation.goal != Conversation.Goal.TALK_WITH_BOOK:
            return Response(
                {"error": "Conversation is not a talk-with-book conversation."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        question = (request.data.get("question") or "").strip()
        if not question:
            return Response(
                {"error": "question is required"}, status=status.HTTP_400_BAD_REQUEST
            )

        # An override applies to this turn only. What is *stored* on the turn is
        # the override itself and not the effective value -- a null there means
        # "the conversation's own", which is what the old server recorded and
        # what lets a conversation's prompt be changed later without rewriting
        # the history of every turn that inherited it.
        override_prompt = request.data.get("system_prompt")
        override_model = request.data.get("model")

        system_prompt = override_prompt or conversation.system_prompt or ""
        material = conversation.context_dense or conversation.context_full
        prompt = f"{system_prompt}\n\n{material}"

        exchanges = [
            (turn.question, turn.answer)
            for turn in conversation.turns.order_by("created_at", "id")
        ]
        answer, messages = answering.answer_dialogue(
            prompt,
            exchanges,
            question,
            model=override_model or conversation.model,
        )

        turn = conversation.turns.create(
            question=question,
            answer=answer,
            system_prompt=override_prompt,
            model=override_model,
            query=conversation.query_latest,
        )
        conversation.conversation_history = {
            "input": messages,
            "latest_response": answer,
        }
        conversation.save(update_fields=["conversation_history", "updated_at"])

        return Response(
            ConversationTurnSerializer(turn).data, status=status.HTTP_201_CREATED
        )


class ConversationTurnViewSet(ModelViewSet):
    """
    /conversation-turn/ and /conversation-turn/<pk>/

    The ownership check on create is not redundant with the queryset filter: the
    queryset governs which turns can be read or changed, while `of_conversation`
    on a create names a conversation that has not been fetched through it. Both
    are needed, and the old server had both.
    """

    serializer_class = ConversationTurnSerializer

    def get_queryset(self):
        return ConversationTurn.objects.filter(
            of_conversation__owned_by=self.request.user
        )

    def perform_create(self, serializer):
        conversation = serializer.validated_data.get("of_conversation")
        if conversation is None or conversation.owned_by != self.request.user:
            raise PermissionDenied("You do not own this conversation.")
        serializer.save()

    @action(detail=True, methods=["post"], url_path="summarize_user_text")
    def summarize_user_text(self, request, pk=None):
        """
        POST /conversation-turn/<pk>/summarize_user_text/
            -> {"question_note": "...", "question_summary": "..."}

        A caption and a dense restatement of what the reader asked.
        """
        return self._summarise(
            request,
            summaries.summarise_question,
            note_field="question_note",
            summary_field="question_summary",
        )

    @action(detail=True, methods=["post"], url_path="summarize_assistant_text")
    def summarize_assistant_text(self, request, pk=None):
        """The same, for what the model answered."""
        return self._summarise(
            request,
            summaries.summarise_answer,
            note_field="answer_note",
            summary_field="answer_summary",
        )

    def _summarise(self, request, write_summary, *, note_field, summary_field):
        turn = self.get_object()

        if not answering.available():
            return needs_a_model(NEEDS_MODEL_TO_SUMMARIZE)

        try:
            written = write_summary(
                turn,
                hint=request.data.get("note"),
                model=request.data.get("model"),
            )
        except answering.AnswerNotUnderstood as exc:
            # Nothing is saved. A half-written caption is worse than none: the
            # reader would have to tell by eye which of the two fields is the
            # model's and which is their own.
            return answered_badly(exc)

        # The note column is 200 characters. A model asked for a one-liner
        # usually obeys, and "usually" is not a length.
        saved = {
            note_field: written[note_field][: summaries.NOTE_LENGTH],
            summary_field: written[summary_field],
        }
        for name, value in saved.items():
            setattr(turn, name, value)
        turn.save(update_fields=[*saved, "updated_at"])

        # **What was saved, not what was said.** The reader's screen puts this
        # straight into the caption it shows, and a response carrying 240
        # characters the row does not hold would differ from the stored turn
        # from the moment it arrived.
        return Response(saved)


class ConversationRefViewSet(ModelViewSet):
    """
    /conversation-ref/<pk>/

    Flat, for the same reason as QuestionAnswerRefViewSet: the workspace header
    pins a reference it holds by id.
    """

    serializer_class = ConversationRefSerializer

    def get_queryset(self):
        return ConversationRef.objects.filter(
            of_conversation__owned_by=self.request.user
        ).select_related("of_conversation")
