import logging
import time
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from slugify import slugify

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; LLMXScraper/1.0)"}
DEFAULT_TIMEOUT = 10


def _fetch(session: requests.Session, url: str) -> str:
    resp = session.get(url, headers=DEFAULT_HEADERS, timeout=DEFAULT_TIMEOUT)
    resp.raise_for_status()
    # polite delay
    time.sleep(1)
    return resp.text


def _discover_sitemaps(base_url: str, session: requests.Session) -> list:
    """Attempt to discover sitemap URLs for the given base domain."""
    parsed = urlparse(base_url)
    root = f"{parsed.scheme}://{parsed.netloc}"
    discovered = []

    # check robots.txt for Sitemap entries
    robots_url = urljoin(root, "robots.txt")
    try:
        text = _fetch(session, robots_url)
        for line in text.splitlines():
            if line.lower().startswith("sitemap:"):
                sitemap_url = line.split(":", 1)[1].strip()
                discovered.append(sitemap_url)
    except Exception:
        logger.info("robots.txt not accessible or no sitemap entry")

    candidates = [
        "sitemap.xml",
        "sitemap_index.xml",
        "sitemap1.xml",
        "sitemap.xml.gz",
        "sitemap_index.xml.gz",
    ]

    for cand in candidates:
        url = urljoin(root + "/", cand)
        if url in discovered:
            continue
        try:
            resp = session.get(url, headers=DEFAULT_HEADERS, timeout=DEFAULT_TIMEOUT)
            if resp.status_code == 200:
                discovered.append(url)
        except Exception:
            continue
        finally:
            time.sleep(1)
    return discovered


def scrape_website(url: str, public_only: bool = False, own_hosts=None) -> dict:
    """Scrape basic information from the given URL.

    ``public_only`` is for a URL that a caller, a model or a search result
    chose: the page is fetched as fetch_url fetches it (public addresses only,
    on every redirect; bounded in size and time; no ~/.netrc logins), and the
    robots.txt and sitemap probes connect only to public addresses. A refused
    URL raises :class:`backend.utils.web_fetch.FetchRefused`, whose message
    says why. Without it any address is fetched.

    ``own_hosts`` is for a page of a website someone added to crawl, which may
    be on their own network: a URL on one of those hosts is fetched as given,
    redirects that stay on them included, and a URL or redirect anywhere else
    is held to the ``public_only`` rule.
    """
    if public_only or own_hosts:
        from backend.utils.hosts import public_only_session, url_host
        from backend.utils.web_fetch import decode_page, fetch_page

        page = fetch_page(url, headers=DEFAULT_HEADERS, public_only=True, own_hosts=own_hosts)
        html, _encoding = decode_page(page.body, page.charset, complete=page.cut is None)
        on_own_host = bool(own_hosts) and url_host(url).rstrip(".") in own_hosts
        session = requests.Session() if on_own_host else public_only_session()
    else:
        session = requests.Session()
        html = _fetch(session, url)
    soup = BeautifulSoup(html, "html.parser")

    parsed = urlparse(url)
    slug = slugify(parsed.path.strip("/")) or "index"

    title = ""
    if soup.title and soup.title.string:
        title = soup.title.string.strip()
    og_title = soup.find("meta", property="og:title")
    if og_title and og_title.get("content"):
        title = og_title["content"].strip()

    keywords = ""
    meta_keywords = soup.find("meta", attrs={"name": "keywords"})
    if meta_keywords and meta_keywords.get("content"):
        keywords = meta_keywords["content"].strip()

    category = ""
    cat = soup.find("meta", attrs={"property": "article:section"}) or soup.find(
        "meta", attrs={"name": "category"}
    )
    if cat and cat.get("content"):
        category = cat["content"].strip()

    featured_image = ""
    img_meta = soup.find("meta", property="og:image")
    if img_meta and img_meta.get("content"):
        featured_image = img_meta["content"].split("/")[-1]

    body = soup.body
    content = body.get_text(separator="\n", strip=True) if body else ""

    metadata = {}
    for tag in soup.find_all("meta"):
        name = tag.get("name") or tag.get("property")
        if name and tag.get("content"):
            metadata[name.lower()] = tag["content"].strip()

    try:
        sitemaps = _discover_sitemaps(url, session)
    finally:
        session.close()

    return {
        "url": url,
        "slug": slug,
        "content": content,
        "keywords": keywords,
        "title": title,
        "featured_image": featured_image,
        "metadata": metadata,
        "category": category,
        "sitemaps": sitemaps,
    }
