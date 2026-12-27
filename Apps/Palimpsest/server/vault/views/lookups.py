"""
Looking a name up on Wikidata.

The one endpoint in this backend that reaches outside it. All of the care lives
in `vault.tools.wikidata`; this is the HTTP shape around it.
"""

from rest_framework.response import Response
from rest_framework.views import APIView

from vault.tools import wikidata


class LookupWikidataView(APIView):
    """
    GET /lookup/wikidata/?query=edward+hyde&facet=person

    **The parameter is `query`**, which is what the Vue app sends and what the
    old server read. `term` and `q` are accepted as aliases, the first because
    the old server took it too and the second because this view briefly invented
    it -- see below.

    `facet` narrows the search when it is one Wikidata can narrow: person or
    people adds the "instance of human" filter, which is the difference between
    finding Edward Hyde the Earl and Edward Hyde the county. It arrives as the
    facet's singular machine name.

    Two answers that are not 200, and both exist because of how this broke:

      * **A missing query is 400**, not an empty result list. This view read `q`
        and nothing else for its first weeks, so every search the app made was a
        search for the empty string -- and `search("")` answers
        `{"results": [], "totalhits": 0}` perfectly happily. The symptom was a
        lookup that found nothing, ever, with a 200 in the log and no error
        anywhere. A request with nothing to search for is a mistake, and saying
        so is what makes the next spelling mismatch loud instead of silent.
      * **A Wikidata outage is 503**, not 500: nothing is wrong with this server,
        and the message says so, so the reader knows to try again rather than
        report a bug.
    """

    #: In the order they are tried. `query` is the real one.
    QUERY_PARAMS = ("query", "term", "q")

    def get(self, request):
        query = ""
        for name in self.QUERY_PARAMS:
            query = (request.query_params.get(name) or "").strip()
            if query:
                break

        if not query:
            return Response(
                {
                    "error": "Nothing to look up.",
                    "detail": (
                        "Pass the text to search for as ?query= (the aliases "
                        "?term= and ?q= are also read)."
                    ),
                },
                status=400,
            )

        result, error = wikidata.search(query, facet=request.query_params.get("facet"))
        if error:
            return Response({"error": error}, status=503)
        return Response(result)
