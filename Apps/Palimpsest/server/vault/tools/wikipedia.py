"""
Fetching a Wikipedia article as plain text, for the identity dossier.

The second outbound destination in this codebase, beside `wikidata.py`, and it
follows that module's conventions for the same reasons: an explicit timeout, a
User-Agent that carries no personal detail, and errors returned rather than
raised -- a Wikipedia outage must read as "the article is unavailable", not as a
failed background job with a traceback.

**One fetcher, not two.** The old project had this and a markdown fetcher for the
article-display view, built on BeautifulSoup and html-to-markdown, with a comment
recording that the pinned converter and the installed one disagreed badly enough
to drop five sixths of an article. None of that is here: the display view is not
migrated, and the dossier wants the text itself rather than a rendering of it.
`prop=extracts&explaintext` gives exactly that, with no HTML parser and no
markdown converter between the article and the model.

**`verify=False` is not carried over.** The old fetch disabled TLS verification,
which was presumably someone's five-minute fix for a certificate problem on one
machine and then stayed. There is nothing to work around here: Wikipedia's
certificate verifies.
"""

import logging
import urllib.parse

import requests

from vault.tools.wikidata import TIMEOUT, user_agent

logger = logging.getLogger(__name__)

API = "https://{lang}.wikipedia.org/w/api.php"


def title_from_url(url):
    """
    `https://en.wikipedia.org/wiki/Edward_Hyde,_1st_Earl_of_Clarendon`
        -> `Edward Hyde, 1st Earl of Clarendon`

    Percent-escapes are decoded, so a Danish or German article title survives the
    round trip. None for anything that is not a `/wiki/` article URL.
    """
    if not url:
        return None
    path = urllib.parse.urlparse(url).path or ""
    marker = "/wiki/"
    if marker not in path:
        return None
    slug = path.split(marker, 1)[1].strip("/")
    if not slug:
        return None
    return urllib.parse.unquote(slug).replace("_", " ")


def lang_from_url(url, default="en"):
    """`https://da.wikipedia.org/wiki/...` -> `da`. Falls back to `default`."""
    host = urllib.parse.urlparse(url or "").hostname or ""
    first = host.split(".")[0]
    if first and first != "www" and host.endswith(".wikipedia.org"):
        return first
    return default


def plaintext(title, lang="en", max_chars=None):
    """
    The whole article as text: `({"title", "text", "link"}, None)` or
    `(None, "message")`.

    Redirects are followed, so a title taken from a Wikidata sitelink still
    resolves after the article has been renamed. A title that does not exist
    comes back as an error rather than as empty text, so a caller cannot mistake
    "no such person" for "nothing written about them" -- which for a dossier is
    the difference between a bad match and no match.
    """
    if not title:
        return None, "A Wikipedia title is required"

    try:
        response = requests.get(
            API.format(lang=lang),
            params={
                "action": "query",
                "prop": "extracts",
                "explaintext": 1,
                "redirects": 1,
                "format": "json",
                "titles": title,
            },
            headers={"User-Agent": user_agent()},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        pages = (response.json().get("query") or {}).get("pages") or {}
    except requests.RequestException as exc:
        return None, f"Could not fetch the Wikipedia article {title!r}: {exc}"
    except ValueError as exc:
        return None, (
            f"Wikipedia returned something that is not JSON for {title!r}: {exc}"
        )

    if not pages:
        return None, f"Wikipedia knows no article {title!r}"

    page = next(iter(pages.values()))
    if "missing" in page or page.get("pageid", 0) < 0:
        return None, f"Wikipedia knows no article {title!r}"

    text = (page.get("extract") or "").strip()
    if not text:
        return None, f"The Wikipedia article {title!r} has no extractable text"

    resolved = page.get("title") or title
    if max_chars and len(text) > max_chars:
        text = text[:max_chars]

    return (
        {
            "title": resolved,
            "text": text,
            "link": (
                f"https://{lang}.wikipedia.org/wiki/"
                f"{urllib.parse.quote(resolved.replace(' ', '_'))}"
            ),
        },
        None,
    )
