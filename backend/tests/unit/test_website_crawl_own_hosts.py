"""A website crawl fetches the site it was given and public addresses, nothing else.

The hosts a person entered for the site (its URL, its sitemap URL) may be on
their own network and are fetched as given. A sitemap, a page URL in it or a
redirect can name any address, so every other host is fetched only where it
resolves to a public address, hop by hop. The web here is a table and the
sessions are stand-ins: no socket is opened and no name is looked up.
"""
import gzip
from types import SimpleNamespace

import pytest
import requests

from backend.utils import hosts, web_fetch, web_scraper

OWN = web_fetch.own_host_names("http://intranet.lan/", "http://intranet.lan/sitemap.xml")
PRIVATE = {"intranet.lan", "printer.lan", "127.0.0.1", "192.168.1.5"}


class _Response:
    raw = None

    def __init__(self, status, location, body, content_type):
        self.status_code, self.location, self.body = status, location, body
        self.headers = {"Content-Type": content_type}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")

    def iter_content(self, chunk_size=None):
        yield self.body

    def close(self):
        pass


class _Session:
    max_redirects = 30

    def __init__(self, public_only, web, asked):
        self.public_only, self.web, self.asked = public_only, web, asked
        self.connections = SimpleNamespace(was_cut=False, cut=lambda: None)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        pass

    def get(self, url, **_kwargs):
        self.asked.append((url, "public-only" if self.public_only else "plain"))
        entry = self.web[url]
        if isinstance(entry, str):
            return _Response(302, entry, b"", "text/html")
        body, content_type = entry if isinstance(entry, tuple) else (entry, "text/html")
        return _Response(200, None, body, content_type)

    def get_redirect_target(self, response):
        return response.location


@pytest.fixture
def web(monkeypatch):
    """{url: body | (body, content type) | redirect target}, and the list of (url, session) asked."""
    pages, asked = {}, []
    monkeypatch.setattr(hosts, "fetch_session", lambda public_only=False: _Session(public_only, pages, asked))
    monkeypatch.setattr(hosts, "private_address_reason", lambda url: (
        f"{hosts.url_host(url)} resolves to a private or local address"
        if hosts.url_host(url) in PRIVATE else None))
    monkeypatch.setattr(web_scraper, "_discover_sitemaps", lambda url, session: [])
    return SimpleNamespace(pages=pages, asked=asked)


def _html(title):
    return f"<html><head><title>{title}</title></head><body>{title} body</body></html>".encode()


def test_the_sites_own_host_is_fetched_as_given_even_on_a_private_address(web):
    web.pages["http://intranet.lan/about"] = _html("About")

    page = web_fetch.fetch_page("http://intranet.lan/about", own_hosts=OWN)

    assert b"About body" in page.body
    assert web.asked == [("http://intranet.lan/about", "plain")]


def test_another_host_is_fetched_only_at_a_public_address(web):
    web.pages["https://cdn.example/page"] = _html("Public")

    assert b"Public" in web_fetch.fetch_page("https://cdn.example/page", own_hosts=OWN).body
    assert web.asked == [("https://cdn.example/page", "public-only")]

    for url in ("http://127.0.0.1:5000/api/settings", "http://192.168.1.5/admin", "http://printer.lan/status"):
        with pytest.raises(web_fetch.FetchRefused):
            web_fetch.fetch_page(url, own_hosts=OWN)
    assert len(web.asked) == 1                    # none of the three was requested


def test_a_redirect_is_held_to_the_same_rule_on_every_hop(web):
    web.pages.update({
        "http://intranet.lan/old": "http://intranet.lan/new",            # stays on the site
        "http://intranet.lan/new": _html("New"),
        "http://intranet.lan/out": "https://cdn.example/landing",        # leaves for a public host
        "https://cdn.example/landing": _html("Landing"),
        "http://intranet.lan/trap": "http://127.0.0.1:5000/api/settings",   # leaves for this machine
        "https://cdn.example/back": "http://printer.lan/status",         # a public host pointing inward
    })

    assert b"New" in web_fetch.fetch_page("http://intranet.lan/old", own_hosts=OWN).body
    assert b"Landing" in web_fetch.fetch_page("http://intranet.lan/out", own_hosts=OWN).body
    assert ("https://cdn.example/landing", "public-only") in web.asked

    for start in ("http://intranet.lan/trap", "https://cdn.example/back"):
        with pytest.raises(web_fetch.FetchRefused):
            web_fetch.fetch_page(start, own_hosts=OWN)
    requested = [url for url, _session in web.asked]
    assert "http://127.0.0.1:5000/api/settings" not in requested and "http://printer.lan/status" not in requested


def test_without_own_hosts_the_two_existing_modes_are_unchanged(web):
    web.pages["http://intranet.lan/about"] = _html("About")

    assert b"About" in web_fetch.fetch_page("http://intranet.lan/about").body          # any address
    with pytest.raises(web_fetch.FetchRefused):
        web_fetch.fetch_page("http://intranet.lan/about", public_only=True)             # public only
    assert web.asked == [("http://intranet.lan/about", "plain")]


def test_a_site_file_comes_back_as_bytes_whatever_its_type(web):
    packed = gzip.compress(b"<urlset/>")
    web.pages["http://intranet.lan/sitemap.xml.gz"] = (packed, "application/gzip")

    assert web_fetch.fetch_site_file("http://intranet.lan/sitemap.xml.gz", OWN) == packed
    with pytest.raises(web_fetch.FetchRefused):
        web_fetch.fetch_site_file("http://printer.lan/sitemap.xml", OWN)


def _sitemap_index(*locs):
    return ('<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + "".join(f"<sitemap><loc>{loc}</loc></sitemap>" for loc in locs) + "</sitemapindex>").encode()


def _urlset(*locs):
    return ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + "".join(f"<url><loc>{loc}</loc></url>" for loc in locs) + "</urlset>").encode()


def test_a_nested_sitemap_off_the_site_and_not_public_is_left_out_and_counted(web):
    from backend.services.google_indexing_service import collect_sitemap_urls

    web.pages.update({
        "http://intranet.lan/sitemap.xml": (_sitemap_index(
            "http://intranet.lan/pages.xml", "https://cdn.example/more.xml", "http://printer.lan/x.xml"), "text/xml"),
        "http://intranet.lan/pages.xml": (_urlset("http://intranet.lan/a"), "text/xml"),
        "https://cdn.example/more.xml": (_urlset("https://cdn.example/b"), "text/xml"),
    })
    refused = []

    pairs = collect_sitemap_urls("http://intranet.lan/sitemap.xml", newest_first=False, refused=refused,
                                 fetch=lambda url: web_fetch.fetch_site_file(url, OWN))

    assert [url for url, _lastmod in pairs] == ["http://intranet.lan/a", "https://cdn.example/b"]
    assert [url for url, _reason in refused] == ["http://printer.lan/x.xml"]
    # Without a list to count into, a refusal is an error as before.
    with pytest.raises(web_fetch.FetchRefused):
        collect_sitemap_urls("http://intranet.lan/sitemap.xml",
                             fetch=lambda url: web_fetch.fetch_site_file(url, OWN))


def test_the_crawl_stores_the_sites_pages_and_public_pages_and_counts_the_rest(web, monkeypatch):
    from backend import models
    from backend.services import website_crawl_service as crawl

    web.pages.update({
        "http://intranet.lan/sitemap.xml": (_urlset(
            "http://intranet.lan/a", "https://cdn.example/b",
            "http://127.0.0.1:5000/api/settings", "http://192.168.1.5/admin",
            "http://intranet.lan/trap"), "text/xml"),
        "http://intranet.lan/a": _html("Page A"),
        "https://cdn.example/b": _html("Page B"),
        "http://intranet.lan/trap": "http://printer.lan/status",
    })
    site = SimpleNamespace(id=7, url="http://intranet.lan/", sitemap="http://intranet.lan/sitemap.xml")
    stored = []

    class _Page:
        url, website_id = "url", "website_id"

        def __init__(self, **fields):
            self.__dict__.update(fields)

    class _Query:
        def filter(self, *_conditions):
            return self

        def all(self):
            return []

    session = SimpleNamespace(get=lambda model, key: site, query=lambda *_columns: _Query(),
                              add=stored.append, commit=lambda: None, rollback=lambda: None)
    monkeypatch.setattr(models, "Website", object)
    monkeypatch.setattr(models, "WebsitePage", _Page)
    monkeypatch.setattr(models, "db", SimpleNamespace(session=session))

    summary = crawl.crawl_website_sitemap(7, delay=0)

    assert (summary["success"], summary["added"], summary["refused"], summary["failed"]) == (True, 2, 3, 0)
    assert sorted((row.url, row.title) for row in stored) == [
        ("http://intranet.lan/a", "Page A"), ("https://cdn.example/b", "Page B")]
    requested = [url for url, _session in web.asked]
    for inward in ("http://127.0.0.1:5000/api/settings", "http://192.168.1.5/admin", "http://printer.lan/status"):
        assert inward not in requested
