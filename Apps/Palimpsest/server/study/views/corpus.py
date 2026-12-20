"""
Asking the corpus, and starting a conversation with it.

Two endpoints, one shape. Both take a graph the reading UI composed, evaluate it
against the library, materialise what comes out, hand that to a language model
with the reader's question, and keep the result -- a `QuestionAnswer` for a
single exchange, a `Conversation` with its first turn for something to continue.

**These are the two places where the graph methodology actually lands.** The
request body is an operator graph, not a search string, and the four things that
happen to it here are each named in that document:

  1. it is **parsed** -- `operators.parse` is the only door in, and a graph that
     does not validate is a 400 with what was wrong;
  2. it is **completed** -- the reader's screen sends a union of branches and a
     branch may be nothing but a picking operator, so the engine appends the
     steps that reach search blocks rather than rejecting a graph for not
     spelling them out (methodology section 7);
  3. it is **evaluated**, read-only, by the same evaluator the search screen
     uses;
  4. it is **materialised** into stamped snippets, which is the only form a
     model can be given.

The graph is then stored on the row, exactly as it was evaluated -- including the
steps the engine added, because what was asked of the library is what should be
re-readable later, not a half-written version of it.

**All of the picked material goes to the model, and `num_results` does not cap
it.** A reader who picks three chapters means three chapters; a silent cap would
drop part of what they chose and the answer would be quietly built on less than
they asked for. A whole book is 400-odd search blocks and will be refused by the
provider for its size -- loudly, which is the better failure. `num_results`
belongs to the search operators, where it is the reader's own parameter, and it
is accepted in the body here only because the Vue app sends it.

**What the direction of the arrow allows.** `study` imports `vault`, which is the
permitted direction; nothing in `vault` knows these endpoints exist.
"""

import markdown

from rest_framework import status
from rest_framework.exceptions import ParseError
from rest_framework.response import Response
from rest_framework.views import APIView

from study.models import Conversation, QuestionAnswer, StudyNote
from study.tools import answering
from vault.models import Book
from vault.tools.corpus import materialise, operators
from vault.tools.corpus.types import QuerysetsData

#: Where an exchange is filed when the request does not say. The old server's
#: name for it, because the reading UI looks it up by this exact title.
GENERAL_STUDIES = "General Studies"

#: What a request gets when it names no system prompt. The reading UI always
#: sends one; this is the floor.
DEFAULT_SYSTEM_PROMPT = (
    "Use the provided passages to answer the question. Format as markdown."
)


class CorpusQuestionView(APIView):
    """
    The half the two endpoints share: graph in, snippets and an answer out.

    Not a mixin and not a base class with hooks -- the two subclasses differ
    only in what they save, so everything up to the saving is here and the
    saving is `_keep`.
    """

    def post(self, request):
        question = (request.data.get("question") or "").strip()

        # `graph` is the word (the methodology calls it a graph, so does this
        # code); `corpus` is accepted because `/search/corpus/` named it that
        # and the Vue app is in production use against both. One graph, two
        # spellings on the wire, and no third spelling added here. The model
        # columns stay `query` and `query_latest`, which are live column names.
        graph_data = request.data.get("graph") or request.data.get("corpus")

        if not answering.available():
            # **Before the body is judged, on purpose.** With no key nothing can
            # be answered whatever the request said, and a reader whose button
            # cannot work should learn that rather than be told their graph was
            # malformed. It is also the same answer, and the same sentence, the
            # route gave before this view existed: a checkout with no key
            # behaves exactly as it did.
            return Response(
                {
                    "error": "not migrated",
                    "detail": (
                        "Asking the corpus a question needs a language model, "
                        "which is not configured in this backend. The corpus "
                        "search itself works and will return the passages; it "
                        "is the answering that cannot be done here."
                    ),
                },
                status=status.HTTP_501_NOT_IMPLEMENTED,
            )

        if not graph_data or not question:
            raise ParseError(detail="A graph and a question are both required.")

        try:
            graph = operators.complete_for_searchblocks(operators.parse(graph_data))
            result = operators.evaluate(graph)
        except operators.NotMigrated as exc:
            # A graph naming an operator this backend does not have -- fuzzy or
            # semantic search. 501 with the reason, never an empty answer: see
            # the methodology's standing rules.
            return Response(
                {"error": "not migrated", "detail": str(exc)},
                status=status.HTTP_501_NOT_IMPLEMENTED,
            )
        except Exception as exc:
            # Validation of the graph, mostly. The body is the caller's.
            raise ParseError(detail=str(exc))

        if isinstance(result, QuerysetsData) and result.searchblock_qs is not None:
            snippets = materialise.materialise_searchblocks(result.searchblock_qs)
        else:
            snippets = []

        system_prompt = request.data.get("system_prompt") or DEFAULT_SYSTEM_PROMPT
        model = request.data.get("model") or answering.DEFAULT_MODEL
        context = materialise.as_context(snippets)
        prompt = f"{system_prompt}\n\n{context}" if context else system_prompt

        try:
            answer = answering.answer_question(prompt, question, model=model)
        except answering.ProviderUnavailable as exc:
            # Between `available()` and here the key can only have gone away by
            # a restart, but the check and the use are two separate facts and
            # the honest answer to the second one is still 501.
            return Response(
                {"error": "not migrated", "detail": str(exc)},
                status=status.HTTP_501_NOT_IMPLEMENTED,
            )

        payload = self._keep(
            request=request,
            graph=graph,
            question=question,
            answer=answer,
            system_prompt=system_prompt,
            model=model,
            context=context,
            snippets=snippets,
        )
        payload.update(
            {
                "answer": answer,
                "answer_html": markdown.markdown(answer),
                "hits": [snippet.as_hit() for snippet in snippets],
            }
        )
        return Response(payload)

    def _keep(self, **kwargs):
        raise NotImplementedError

    @staticmethod
    def _link_books(references, snippets):
        """
        Point the saved row at every book its material came from.

        `in_book_mn` is written beside the foreign key on purpose: the machine
        name is the durable half of a library reference and the key is a cache
        of it. See study/models/references.py.
        """
        book_ids = materialise.books_of(snippets)
        for book in Book.objects.filter(id__in=book_ids):
            references.get_or_create(in_book=book, in_book_mn=book.machine_name)


class AskCorpusView(CorpusQuestionView):
    """
    POST /api/study/ask/corpus/

    One question, one answer, kept as a `QuestionAnswer` under the reader's
    "General Studies" note.

    **Which model answered is not recorded here.** `QuestionAnswer` has no
    `model` column in production and this is not the place to add one; a
    `Conversation` does have it, and records it. The asymmetry is production's.
    """

    def _keep(self, request, graph, question, answer, snippets, **unused):
        note, _ = StudyNote.objects.get_or_create(
            owned_by=request.user, title=GENERAL_STUDIES
        )
        qa = QuestionAnswer.objects.create(
            owned_by=request.user,
            of_studynote=note,
            is_canned=False,
            # The column is 250 characters and a reader's question is not.
            title=question[:250],
            question=question,
            answer=answer,
            query=graph.model_dump(),
        )
        self._link_books(qa.references, snippets)
        return {"qa_id": qa.id}


class ConverseCorpusView(CorpusQuestionView):
    """
    POST /api/study/converse/corpus/

    The same question, kept as a `Conversation` with its first turn, so it can
    be continued. **Continuing it cannot be done here yet** -- adding a turn is
    still a 501 in urls.py -- so what this creates is a conversation with one
    exchange in it and the context it was answered from.
    """

    def _keep(
        self,
        request,
        graph,
        question,
        answer,
        system_prompt,
        model,
        context,
        snippets,
        **unused,
    ):
        conversation = Conversation.objects.create(
            owned_by=request.user,
            title=question[:200],
            # The material itself, kept whole. `context_dense` is the condensed
            # rewrite, and condensing is one of the four routes that still needs
            # a model.
            context_full=context,
            goal=Conversation.Goal.TALK_WITH_BOOK,
            system_prompt=system_prompt,
            model=model,
            query_latest=graph.model_dump(),
            conversation_history={
                "input": [
                    {"role": "developer", "content": f"{system_prompt}\n\n{context}"},
                    {"role": "user", "content": question},
                ]
            },
        )
        conversation.turns.create(
            question=question,
            answer=answer,
            query=graph.model_dump(),
            system_prompt=system_prompt,
            model=model,
        )
        self._link_books(conversation.references, snippets)
        return {"conversation_id": conversation.id}
