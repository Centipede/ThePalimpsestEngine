"""
How a stored operator graph is served.

`QuestionAnswer.query`, `ConversationTurn.query` and `Conversation.query_latest`
hold the graph that found the material an exchange was built from -- the operator
vocabulary in Documentation/Planning/GraphMethodology.md, stored as JSON.

All three default to `{}`, and an empty graph is not a graph. The old server
**dropped the key entirely** in that case rather than serving `{}` or `null`, so
the frontend can test for the key's presence to decide whether there is a corpus
to re-open. Reproduced here, because a stored `{}` arriving as a present-but-
empty query would make a dead button appear beside every hand-written note.
"""


class OptionalQueryMixin:
    """Removes `query` / `query_latest` from the output when there is none."""

    #: The graph-bearing fields this serializer may carry.
    query_fields = ("query", "query_latest")

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for field in self.query_fields:
            if field in data and not data[field]:
                data.pop(field)
        return data
