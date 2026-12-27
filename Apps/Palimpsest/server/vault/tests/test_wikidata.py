"""
The Wikidata lookups, and the four defects that did not come over with them.

No network: `requests.get` is replaced throughout. What is being tested is the
shape of the call and the handling of what comes back -- which is where all four
of the old version's problems were.
"""

from unittest import mock

from django.test import SimpleTestCase

from vault.tools import wikidata

SEARCH_BODY = {
    "query": {
        "search": [
            {
                "title": "Q7259",
                "snippet": 'Edward <span class="searchmatch">Hyde</span>, '
                "1st Earl of Clarendon &amp; statesman",
                "titlesnippet": 'Edward <span class="searchmatch">Hyde</span>',
                "pageid": 9999,
            }
        ],
        "searchinfo": {"totalhits": 41},
    }
}


def fake_response(body):
    response = mock.Mock()
    response.json.return_value = body
    response.raise_for_status.return_value = None
    return response


class RequestShapeTests(SimpleTestCase):
    """The three things the old call got wrong about its own request."""

    def test_tls_verification_is_not_disabled(self):
        """
        The old calls passed `verify=False` to every wikidata.org request, which
        makes the lookup trivially interceptable for no benefit at all.
        """
        with mock.patch(
            "vault.tools.wikidata.requests.get", return_value=fake_response(SEARCH_BODY)
        ) as get:
            wikidata.search("hyde")
        self.assertNotIn("verify", get.call_args.kwargs)

    def test_every_request_carries_a_timeout(self):
        """Without one, requests waits for ever and a hung lookup holds a worker."""
        with mock.patch(
            "vault.tools.wikidata.requests.get", return_value=fake_response(SEARCH_BODY)
        ) as get:
            wikidata.search("hyde")
        self.assertEqual(get.call_args.kwargs["timeout"], wikidata.TIMEOUT)

    def test_the_user_agent_carries_no_personal_detail(self):
        """
        The old User-Agent embedded the owner's email address, so every search
        published it to a third party. Wikimedia asks automated clients to
        identify themselves, which a product name and version does.
        """
        agent = wikidata.user_agent()
        self.assertTrue(agent.startswith("Palimpsest/"))
        self.assertNotIn("@", agent)

    def test_a_person_facet_narrows_the_search_to_humans(self):
        """
        The difference between finding Edward Hyde the Earl and Edward Hyde the
        county in Nevada.
        """
        with mock.patch(
            "vault.tools.wikidata.requests.get", return_value=fake_response(SEARCH_BODY)
        ) as get:
            wikidata.search("edward hyde", facet="person")
        self.assertEqual(
            get.call_args.kwargs["params"]["srsearch"], "edward hyde:P31=Q5"
        )

    def test_the_filters_own_target_is_not_offered_as_a_candidate(self):
        """
        Because the filter rides inside the search string, Wikidata answers a
        person search with "human" (Q5) at the top of the list, every time. The
        curator is then offered "Link to this" beside it, which can only be a
        mistake. Only the exact QID the filter names is dropped: a real entity
        that happens to be called "human" is still a candidate.
        """
        body = {
            "query": {
                "search": [
                    {
                        "title": "Q5",
                        "snippet": "any single member of Homo sapiens",
                        "titlesnippet": "human",
                        "pageid": 1,
                    },
                    {
                        "title": "Q26825",
                        "snippet": "Greek historian and geographer",
                        "titlesnippet": "Herodotus",
                        "pageid": 2,
                    },
                ],
                "searchinfo": {"totalhits": 37},
            }
        }
        with mock.patch(
            "vault.tools.wikidata.requests.get", return_value=fake_response(body)
        ):
            result, error = wikidata.search("herodotus", facet="person")
        self.assertIsNone(error)
        self.assertEqual([hit["title"] for hit in result["results"]], ["Q26825"])

    def test_q5_survives_a_search_that_did_not_filter_by_it(self):
        """Someone searching for "human" itself gets the entity they asked for."""
        body = {
            "query": {
                "search": [
                    {
                        "title": "Q5",
                        "snippet": "any single member of Homo sapiens",
                        "titlesnippet": "human",
                        "pageid": 1,
                    }
                ],
                "searchinfo": {"totalhits": 1},
            }
        }
        with mock.patch(
            "vault.tools.wikidata.requests.get", return_value=fake_response(body)
        ):
            result, _ = wikidata.search("human")
        self.assertEqual([hit["title"] for hit in result["results"]], ["Q5"])

    def test_an_unrecognised_facet_narrows_nothing(self):
        """A facet is a hint from the reader, not a contract."""
        with mock.patch(
            "vault.tools.wikidata.requests.get", return_value=fake_response(SEARCH_BODY)
        ) as get:
            wikidata.search("edward hyde", facet="vegetable")
        self.assertEqual(get.call_args.kwargs["params"]["srsearch"], "edward hyde")


class ResponseHandlingTests(SimpleTestCase):
    def test_snippet_markup_is_stripped_and_entities_decoded(self):
        """
        Without a whole HTML parser: the only markup in a Wikidata snippet is
        the span it wraps matches in.
        """
        with mock.patch(
            "vault.tools.wikidata.requests.get", return_value=fake_response(SEARCH_BODY)
        ):
            result, error = wikidata.search("hyde")

        self.assertIsNone(error)
        self.assertEqual(
            result["results"][0]["snippet"],
            "Edward Hyde, 1st Earl of Clarendon & statesman",
        )
        self.assertEqual(result["totalhits"], 41)

    def test_an_empty_query_asks_wikidata_nothing(self):
        with mock.patch("vault.tools.wikidata.requests.get") as get:
            result, error = wikidata.search("   ")
        get.assert_not_called()
        self.assertIsNone(error)
        self.assertEqual(result, {"results": [], "totalhits": 0})

    def test_a_network_failure_is_an_error_not_an_exception(self):
        """
        A Wikidata outage must read as "the lookup is unavailable", not as a 500
        on a page that was otherwise working.
        """
        import requests

        with mock.patch(
            "vault.tools.wikidata.requests.get",
            side_effect=requests.ConnectionError("no route to host"),
        ):
            result, error = wikidata.search("hyde")

        self.assertIsNone(result)
        self.assertIn("unavailable", error)

    def test_a_label_fetch_failure_returns_none_rather_than_raising(self):
        """
        link_identity depends on this: a failed name fetch must not cost the
        reader the link they just made.
        """
        import requests

        with mock.patch(
            "vault.tools.wikidata.requests.get",
            side_effect=requests.Timeout("too slow"),
        ):
            self.assertIsNone(wikidata.english_label("Q7259"))

    def test_an_entity_with_no_english_article_has_no_link(self):
        body = {"entities": {"Q7259": {"sitelinks": {"dawiki": {"url": "x"}}}}}
        with mock.patch(
            "vault.tools.wikidata.requests.get", return_value=fake_response(body)
        ):
            self.assertIsNone(wikidata.wikipedia_link("Q7259"))

    def test_a_percent_escaped_article_url_is_unquoted(self):
        body = {
            "entities": {
                "Q1": {
                    "sitelinks": {
                        "enwiki": {
                            "title": "Århus",
                            "url": "https://en.wikipedia.org/wiki/%C3%85rhus",
                        }
                    }
                }
            }
        }
        with mock.patch(
            "vault.tools.wikidata.requests.get", return_value=fake_response(body)
        ):
            link = wikidata.wikipedia_link("Q1")
        self.assertEqual(link["url"], "https://en.wikipedia.org/wiki/Århus")
