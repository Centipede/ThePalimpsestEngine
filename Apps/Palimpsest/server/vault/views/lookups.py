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
    GET /lookup/wikidata/?q=edward+hyde&facet=person

    `facet` narrows the search when it is one Wikidata can narrow -- person or
    people adds the "instance of human" filter, which is the difference between
    finding Edward Hyde the Earl and Edward Hyde the county.

    A Wikidata outage answers 503, not 500: nothing is wrong with this server,
    and the message says so, so the reader knows to try again rather than report
    a bug.
    """

    def get(self, request):
        query = request.query_params.get("q", "")
        facet = request.query_params.get("facet")

        result, error = wikidata.search(query, facet=facet)
        if error:
            return Response({"error": error}, status=503)
        return Response(result)
