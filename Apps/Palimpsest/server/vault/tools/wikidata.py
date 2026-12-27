"""
The two outbound lookups: searching Wikidata, and resolving a QID.

**The only code in this repository that talks to the network**, which is why it
is one small module with everything explicit.

Four things are deliberately different from the version this came from, and each
of them was a defect there:

  * **`verify=False` is not carried over.** The old calls disabled TLS
    verification on every request to wikidata.org. There is no reason for it and
    it makes the lookup trivially interceptable.

  * **The User-Agent carries no personal detail.** The old one embedded the
    owner's email address, so every search published it to a third party.
    Wikimedia's policy asks automated clients to identify themselves, which
    `Palimpsest/<version>` does; set `PALIMPSEST_USER_AGENT` to say more.

  * **Snippet markup is stripped with `re` and `html.unescape`**, not with
    BeautifulSoup. The input is a search snippet whose only markup is the
    `<span class="searchmatch">` Wikidata wraps matches in. A whole HTML parser
    for that is a dependency bought for nothing.

  * **Every request has an explicit timeout.** Without one, `requests` waits for
    ever, and a hung lookup holds a gunicorn worker until someone notices.

Errors are returned, never raised through to the caller: a Wikidata outage must
read as "the lookup is unavailable", not as a 500 on a page that was otherwise
working.
"""

import html
import logging
import os
import re
import urllib.parse

import requests

logger = logging.getLogger(__name__)

API = "https://www.wikidata.org/w/api.php"

# Generous enough for a slow day at Wikidata, short enough that a hung lookup
# does not hold a worker: (connect, read).
TIMEOUT = (5, 15)

# Wikimedia asks automated clients to identify themselves. Nothing personal and
# nothing about this host -- see the module docstring.
DEFAULT_USER_AGENT = "Palimpsest/0.1 (+https://github.com/; automated library lookup)"

SEARCHMATCH = re.compile(r"<[^>]+>")


def user_agent():
    return os.environ.get("PALIMPSEST_USER_AGENT") or DEFAULT_USER_AGENT


def _strip_markup(snippet):
    """A search snippet's text, with Wikidata's match highlighting removed."""
    if not snippet:
        return ""
    return html.unescape(SEARCHMATCH.sub("", snippet)).strip()


def _get(params):
    response = requests.get(
        API, params=params, headers={"User-Agent": user_agent()}, timeout=TIMEOUT
    )
    response.raise_for_status()
    return response.json()


def search(query, facet=None, limit=20):
    """
    Search Wikidata, as `({'results': [...], 'totalhits': n}, None)`.

    `facet` narrows the search when it is one this knows how to narrow:
    person/people appends Wikidata's own "instance of human" filter, which is
    the difference between finding Edward Hyde the Earl and Edward Hyde the
    county. An unrecognised facet simply does not narrow anything -- it is a hint
    from the reader, not a contract.
    """
    query = (query or "").strip()
    if not query:
        return {"results": [], "totalhits": 0}, None

    srsearch = query
    filter_qid = None
    if facet in ("person", "people"):
        # Wikidata's own "instance of human" shortcut, which travels inside the
        # search string rather than as a parameter of its own.
        filter_qid = "Q5"
        srsearch = f"{query}:P31={filter_qid}"

    try:
        data = _get(
            {
                "action": "query",
                "list": "search",
                "srsearch": srsearch,
                "format": "json",
                "uselang": "en",
                "srnamespace": 0,
                "srlimit": limit,
                "srprop": "snippet|titlesnippet",
            }
        )
    except requests.RequestException as exc:
        logger.warning("Wikidata search failed for %r: %s", query, exc)
        return None, f"The Wikidata lookup is unavailable: {exc}"
    except ValueError as exc:
        logger.warning("Wikidata search returned no JSON for %r: %s", query, exc)
        return None, "Wikidata returned something that was not JSON"

    search_results = (data.get("query") or {}).get("search")
    if not search_results:
        return {"results": [], "totalhits": 0}, None

    results = [
        {
            "title": hit["title"],
            "snippet": _strip_markup(hit.get("snippet")),
            "titlesnippet": _strip_markup(hit.get("titlesnippet")),
            "pageid": hit.get("pageid"),
        }
        for hit in search_results
        # The filter's own target comes back as a hit, because the filter rides
        # inside the search string: a person search answers with "human" (Q5)
        # first, every time. A curator offered "Link to this" beside it has been
        # offered a mistake. Only the exact QID the filter names is dropped.
        if hit["title"] != filter_qid
    ]
    totalhits = (data["query"].get("searchinfo") or {}).get("totalhits", 0)
    return {"results": results, "totalhits": totalhits}, None


def english_label(qid):
    """The entity's English label, or None. Never raises."""
    try:
        data = _get(
            {
                "action": "wbgetentities",
                "ids": qid,
                "format": "json",
                "props": "labels",
                "languages": "en",
            }
        )
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Wikidata label fetch failed for %s: %s", qid, exc)
        return None

    entity = (data.get("entities") or {}).get(qid) or {}
    return ((entity.get("labels") or {}).get("en") or {}).get("value")


def wikipedia_link(qid, lang="en"):
    """
    The entity's Wikipedia article as `{'title': ..., 'url': ...}`, or None.

    The URL is unquoted so that a title with non-ASCII characters is readable in
    the database and in a link, rather than stored as percent-escapes.
    """
    try:
        data = _get(
            {
                "action": "wbgetentities",
                "ids": qid,
                "format": "json",
                "props": "sitelinks/urls",
            }
        )
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Wikidata sitelink fetch failed for %s: %s", qid, exc)
        return None

    entity = (data.get("entities") or {}).get(qid) or {}
    sitelink = (entity.get("sitelinks") or {}).get(f"{lang}wiki")
    if not sitelink or not sitelink.get("url"):
        return None
    return {
        "title": sitelink.get("title"),
        "url": urllib.parse.unquote(sitelink["url"]),
    }
