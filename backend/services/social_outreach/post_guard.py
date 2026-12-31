"""What outreach never posts: an answer to itself, or a link that is not ours.

Two checks, each asked when a draft is written and again when it is about to
post, so a draft approved before a rule existed is still held to it.

Own content. A comment or reply is refused when
  * the post it answers was written by this account (``own_content``),
  * the comment it answers was written by this account (``own_content``),
  * this account already commented in the thread
    (``already_replied_in_thread``), unless a person marked the draft as a
    follow-up (``allow_follow_up``).
"This account" is the profile's handle, the names the platform settings
carry, and at post time the account the page itself shows as signed in. What
the account posted before comes from social_outreach_log (``record_refusal``).
Right before the submit step the page is read (``page_refusal``): the author
of the post, of the comment the focused box answers, and of the comments on
the page. A page that cannot be read posts nothing (``author_unreadable``).

A YouTube reply answers a viewer under the account's own video, and YouTube
nests every reply under the thread's first comment, which is often the
account's own. So there the test is the thread itself: its newest comment
must be someone else's, and its replies must be open to read.

Own community. Nothing is drafted for or posted to the install's own
community (``own_community``): on Reddit, the subreddit named after the
profile's name or account handle. Promoting a project inside its own
community is talking to itself, so this holds for comments, shares and posts
alike, in the scouts, the drafters and at post time.

Links. Every link in a draft must be one the install already calls its own
(``own_links``: the profile's site, repo and videos, the links in the pitch
sheet, the share links and monitored videos in the targets file, and the
materials bin) or the
thread it is posted in, and no word may be a near miss of the product's name
(``link_problems``). An install with no links of its own has nothing to
compare against, so only the name is checked.

The refusal's ``reason`` is what goes in the row's abort_reason; ``message``
is for the person.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Iterable, NamedTuple, Optional
from urllib.parse import parse_qs, urlparse

logger = logging.getLogger(__name__)

OWN_CONTENT = "own_content"
ALREADY_REPLIED = "already_replied_in_thread"
AUTHOR_UNREADABLE = "author_unreadable"
LINK_CHECK_FAILED = "link_check_failed"
OWN_COMMUNITY = "own_community"

# Actions that answer something. A share or a post is the account's own new
# post and answers nothing.
ANSWERS = ("comment", "reply")

# Rows that are, or may be, live on the platform.
_LIVE_STATUSES = ("posted", "submitting")
_MAYBE_LIVE = "submitted_unconfirmed"

FOLLOW_UP_KEY = "follow_up"


class Refusal(NamedTuple):
    code: str
    detail: str

    @property
    def reason(self) -> str:
        """The row's abort_reason."""
        return f"{self.code}: {self.detail}"[:512]

    @property
    def message(self) -> str:
        """The same, for the person who pressed the button."""
        lead = {
            OWN_CONTENT: "Nothing was posted: this would answer our own content",
            ALREADY_REPLIED: (
                "Nothing was posted: this account already commented in this thread, and outreach "
                "leaves one comment per thread unless you ask for a follow-up"
            ),
            AUTHOR_UNREADABLE: (
                "Nothing was posted: the page did not show who wrote what this answers, so it "
                "could not be told apart from our own content"
            ),
            LINK_CHECK_FAILED: "Nothing was posted: the draft's links or product name did not pass the check",
            OWN_COMMUNITY: "Nothing was posted: outreach does not promote in its own community",
        }.get(self.code, "Nothing was posted")
        return f"{lead} ({self.detail})."


# --- who we are ------------------------------------------------------------

def norm_name(name: Optional[str]) -> str:
    """An account name as compared: no u/ or @, case-folded."""
    text = " ".join(str(name or "").split()).casefold()
    text = re.sub(r"^(?:/?u/|@)", "", text)
    return text.strip()


def our_names(platform: Optional[str], extra: Iterable[str] = ()) -> set[str]:
    """Every name this install is known to post under on ``platform``."""
    from backend.services.social_outreach import profile

    platform = (platform or "").strip().lower()
    names = {profile.load().account_handle}
    if platform == "facebook":
        from backend.services.social_outreach.facebook_outreach import GROUP_POST_AS_ENV, POST_AS_ENV

        for setting in (POST_AS_ENV, GROUP_POST_AS_ENV):
            names.update((os.environ.get(setting) or "").split(","))
    if platform == "youtube":
        names.update(_connected_youtube_names())
    names.update(extra)
    return {n for n in (norm_name(name) for name in names) if n}


def _community_key(name: Optional[str]) -> str:
    """A community or product name as compared: letters and digits only."""
    return re.sub(r"[^a-z0-9]", "", str(name or "").casefold())


def reddit_community(url: Optional[str]) -> str:
    """The subreddit a Reddit URL is in ("" when it names none)."""
    parsed = urlparse(url or "")
    host = _host(parsed.hostname)
    if host != "reddit.com" and not host.endswith(".reddit.com"):
        return ""
    m = re.match(r"/r/([^/]+)", parsed.path or "")
    return m.group(1) if m else ""


def is_own_community(platform: Optional[str], community: Optional[str]) -> bool:
    """True when ``community`` is this install's own: on Reddit, the
    subreddit named after the profile's name or its account handle."""
    if (platform or "").strip().lower() != "reddit":
        return False
    key = _community_key(community)
    if not key:
        return False
    from backend.services.social_outreach import profile

    current = profile.load()
    return key in {k for k in (_community_key(current.name), _community_key(norm_name(current.account_handle))) if k}


def community_refusal(platform: Optional[str], target_url: Optional[str]) -> Optional[Refusal]:
    """Why nothing may be drafted for or posted at ``target_url``: it is in
    the install's own community. None otherwise."""
    community = reddit_community(target_url) if (platform or "").strip().lower() == "reddit" else ""
    if community and is_own_community(platform, community):
        return Refusal(OWN_COMMUNITY, f"r/{community} is this project's own community")
    return None


def _connected_youtube_names() -> list[str]:
    try:
        from flask import has_app_context

        if not has_app_context():
            return []
        from backend.services.social_outreach import api_post

        connection = api_post.account()
        if connection is None:
            return []
        return [connection.handle or "", connection.display_name or ""]
    except Exception as e:  # noqa: BLE001 - the profile handle still stands
        logger.warning("post guard: connected YouTube account unreadable: %s", e)
        return []


# --- what we posted before ---------------------------------------------------

_HOST_PREFIXES = ("www.", "old.", "new.", "m.", "mobile.")
# Query parameters that name the thing a URL points at; the rest is tracking.
_ID_PARAMS = ("v", "lc", "story_fbid", "fbid", "id")


def _host(url_host: Optional[str]) -> str:
    host = (url_host or "").lower().rstrip(".")
    for prefix in _HOST_PREFIXES:
        if host.startswith(prefix):
            return host[len(prefix):]
    return host


def canonical_url(url: Optional[str]) -> str:
    """``url`` as compared with another: host without www, path without the
    trailing slash, and only the query parameters that identify a post."""
    if not url:
        return ""
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = _host(parsed.hostname)
    if not host:
        return ""
    query = parse_qs(parsed.query)
    kept = "&".join(f"{k}={query[k][0]}" for k in _ID_PARAMS if query.get(k))
    return f"{host}{parsed.path.rstrip('/')}" + (f"?{kept}" if kept else "")


def _same_target(thread_id, url, other_thread_id, other_url) -> bool:
    if thread_id and other_thread_id and str(thread_id) == str(other_thread_id):
        return True
    a, b = canonical_url(url), canonical_url(other_url)
    return bool(a) and a == b


def _live_rows(platform: str, exclude_id: Optional[int]) -> list:
    from sqlalchemy import and_, func, or_

    from backend.models import SocialOutreachLog

    query = (
        SocialOutreachLog.query
        .filter(func.lower(SocialOutreachLog.platform) == platform)
        .filter(or_(
            SocialOutreachLog.status.in_(_LIVE_STATUSES),
            and_(
                SocialOutreachLog.status == "aborted",
                SocialOutreachLog.abort_reason.like(f"%{_MAYBE_LIVE}%"),
            ),
        ))
    )
    if exclude_id is not None:
        query = query.filter(SocialOutreachLog.id != exclude_id)
    return query.order_by(SocialOutreachLog.id.asc()).all()


def record_refusal(
    platform: Optional[str],
    action: Optional[str],
    target_url: Optional[str],
    target_thread_id: Optional[str],
    *,
    exclude_id: Optional[int] = None,
    author: str = "",
    follow_up: bool = False,
    extra_names: Iterable[str] = (),
    prior: Optional[list] = None,
) -> Optional[Refusal]:
    """Why a draft for this target may not be written or posted, from what is
    already known without the page: whether the target is the install's own
    community (any action), and for a comment or reply who wrote what it answers
    (``author``, when the scout recorded it) and what this account posted
    before. ``prior`` replaces the query for the account's live rows.

    A log that cannot be read refuses: unknown must not mean "post".
    """
    platform = (platform or "").strip().lower()
    action = (action or "").strip().lower()
    own = community_refusal(platform, target_url)
    if own:
        return own
    if action not in ANSWERS:
        return None
    ours = our_names(platform, extra_names)
    if author and norm_name(author) in ours:
        return Refusal(OWN_CONTENT, f"it answers {author}, which is this account")
    if prior is None:
        try:
            prior = _live_rows(platform, exclude_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("post guard: outreach log unreadable: %s", e)
            return Refusal(AUTHOR_UNREADABLE, "the outreach log could not be read")
    commented = []
    for row in prior:
        if exclude_id is not None and row.id == exclude_id:
            continue
        theirs = (row.action or "").strip().lower()
        if theirs in ANSWERS:
            if _same_target(target_thread_id, target_url, row.target_thread_id, row.target_url):
                commented.append(row.id)
        elif target_thread_id and str(row.target_thread_id or "") == str(target_thread_id):
            # A share or post is recorded under the id of the thread it started.
            return Refusal(OWN_CONTENT, f"the thread is our own post, outreach row #{row.id}")
    if commented and not follow_up:
        rows = ", ".join(f"#{i}" for i in commented[:5])
        return Refusal(ALREADY_REPLIED, f"outreach row {rows} is already posted there")
    return None


def _json_dict(text: Optional[str]) -> Optional[dict]:
    if not text or not text.lstrip().startswith("{"):
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def follow_up_allowed(row) -> bool:
    """True when a person asked for this draft to go into a thread the
    account already commented in."""
    source = _json_dict(getattr(row, "source_json", None)) or {}
    return source.get(FOLLOW_UP_KEY) is True


def allow_follow_up(event_id: int) -> bool:
    """Mark draft ``event_id`` as a follow-up a person asked for. Only a
    person's own request calls this (the draft, edit and Post now routes);
    no scout or drafter does."""
    from backend.models import SocialOutreachLog, db

    row = db.session.get(SocialOutreachLog, event_id)
    if row is None:
        return False
    source = _json_dict(row.source_json) or {}
    source[FOLLOW_UP_KEY] = True
    row.source_json = json.dumps(source, ensure_ascii=False)
    db.session.commit()
    return True


def _recorded_author(row) -> str:
    """Who wrote what ``row`` answers, as the scout recorded it; "" when it
    did not."""
    source = _json_dict(getattr(row, "source_json", None)) or {}
    if source.get("author"):
        return str(source["author"])
    envelope = _json_dict(getattr(row, "draft_text", None)) or {}
    return str(envelope.get("incoming_author") or envelope.get("author") or "")


def candidate_refusal(row, payload: dict, *, prior=None) -> Optional[Refusal]:
    """``record_refusal`` for a scout's candidate, before any words are
    written for it. ``payload`` is the candidate's recon payload."""
    payload = payload if isinstance(payload, dict) else {}
    return record_refusal(
        row.platform, row.action, row.target_url, row.target_thread_id,
        exclude_id=row.id,
        author=str(payload.get("incoming_author") or payload.get("author") or ""),
        follow_up=follow_up_allowed(row),
        extra_names=[str(payload.get("posts_as") or "")], prior=prior,
    )


def queue_refusal(row, prior: Optional[list] = None) -> Optional[Refusal]:
    """Why a queued draft may not post, from the log and its own text."""
    refusal = record_refusal(
        row.platform, row.action, row.target_url, row.target_thread_id,
        exclude_id=row.id, author=_recorded_author(row), follow_up=follow_up_allowed(row),
        prior=prior,
    )
    if refusal:
        return refusal
    problems = link_problems(post_text(row), thread_url=row.target_url)
    if problems:
        return Refusal(LINK_CHECK_FAILED, "; ".join(problems))
    return None


def turn_away(row) -> Optional[str]:
    """Refuse an approved draft at the moment it would post. Returns what to
    tell the person, or None when the draft may go on.

    A draft that can never post as written (it answers our own content, or
    its links fail) is closed as aborted with the reason. One refused only
    because the account already commented in the thread stays approved, so a
    person can still ask for the follow-up.
    """
    if getattr(row, "status", None) != "approved":
        return None
    refusal = queue_refusal(row)
    if refusal is None:
        return None
    if refusal.code != ALREADY_REPLIED:
        from backend.services.social_outreach import transitions

        transitions.move(row.id, "aborted", ("approved",), abort_reason=refusal.reason)
    logger.warning("post guard: draft %s refused before posting: %s", row.id, refusal.reason)
    return refusal.message


# --- links and the product's name ---------------------------------------------

# Endings that make a bare word.word a link a platform will turn clickable.
# File endings (py, md, js, sh) are left out on purpose: "setup.py" is not a link.
_TLDS = (
    "com", "org", "net", "io", "ai", "dev", "app", "co", "gg", "tv", "me", "xyz", "info",
    "edu", "gov", "us", "uk", "ca", "de", "fr", "eu", "be", "ly", "to", "fm", "tech",
    "cloud", "site", "online", "link", "page", "blog", "art", "video",
)
_URL_TAIL = r"[^\s<>()\[\]\"'`]*"
_SCHEME_URL = re.compile(r"(?i)(?:https?://|www\.)" + _URL_TAIL)
_BARE_URL = re.compile(
    r"(?i)(?<![\w@/.\-])((?:[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?\.)+(?:" + "|".join(_TLDS) + r"))"
    r"(?![a-z0-9\-])(/" + _URL_TAIL + r")?"
)
_TRAILING = ".,;:!?*_~"

# A name shorter than this is too close to ordinary words for a near-miss
# test to mean anything ("notes" is one letter from "votes").
NAME_MIN_CHARS = 8
# Letters a host or name may differ by and still be read as a misspelling.
# guardvark, gaurdvark and guaardvrak are all within 2 of guaardvark.
NEAR_MISS_DISTANCE = 2


def edit_distance(a: str, b: str) -> int:
    """Edits between two words: insert, delete, replace, or swap two
    neighbouring letters (optimal string alignment)."""
    if a == b:
        return 0
    prev2: list[int] = []
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[-1]


def links_in(text: Optional[str]) -> list[str]:
    """Every link in ``text``, with or without a scheme, in order, once each."""
    text = text or ""
    found: list[tuple[int, str]] = []
    taken: list[tuple[int, int]] = []
    for m in _SCHEME_URL.finditer(text):
        found.append((m.start(), m.group(0)))
        taken.append(m.span())
    for m in _BARE_URL.finditer(text):
        if any(start <= m.start() < end for start, end in taken):
            continue
        found.append((m.start(), m.group(0)))
    out: list[str] = []
    for _pos, link in sorted(found):
        link = link.rstrip(_TRAILING)
        if link and link not in out and _parts(link)[0]:
            out.append(link)
    return out


def _parts(link: str) -> tuple[str, str, dict]:
    parsed = urlparse(link if "://" in link else f"https://{link}")
    return _host(parsed.hostname), parsed.path.rstrip("/").lower(), parse_qs(parsed.query)


def _video_id(link: str) -> str:
    host, path, query = _parts(link)
    raw_path = urlparse(link if "://" in link else f"https://{link}").path.rstrip("/")
    if host == "youtu.be":
        return raw_path.lstrip("/")
    if host == "youtube.com" or host.endswith(".youtube.com"):
        if query.get("v"):
            return query["v"][0]
        m = re.match(r"/(?:shorts|live|embed)/([^/]+)", raw_path)
        return m.group(1) if m else ""
    return ""


def _targets_links() -> list[str]:
    """The links the targets file names as the account's own: what a
    self-share links to, and the account's videos that recon watches."""
    from pathlib import Path

    root = os.environ.get("GUAARDVARK_ROOT") or str(Path(__file__).resolve().parents[3])
    try:
        cfg = json.loads((Path(root) / "data" / "agent" / "social_outreach_targets.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(cfg, dict):
        return []
    found = list((cfg.get("reddit") or {}).get("share_urls") or [])
    found += list((cfg.get("youtube") or {}).get("monitored_videos") or [])
    return [link for link in found if isinstance(link, str) and link.strip()]


def _pitch_links() -> list[str]:
    """The links written in the pitch sheet the drafter reads."""
    from backend.services.social_outreach import persona

    return links_in(persona._load_pitch_md())


def own_links(current=None) -> list[str]:
    """Every link this install already treats as its own, beyond the
    profile's site and repo: the profile's videos, each link written in the
    pitch sheet, and the targets file's own links."""
    from backend.services.social_outreach import profile

    current = current or profile.load()
    from backend.services.social_outreach import materials

    links = [item.get("url") or "" for item in current.videos]
    links += _pitch_links()
    links += _targets_links()
    links += materials.urls()
    return [link for link in links if link]


def _drop_lowered(values: Iterable[str]) -> set[str]:
    """``values`` without the all-lower-case copies of another value. A
    video id or an invite code is case-sensitive, so where two listed forms
    differ only in case the lower-case one lost its capitals and leads
    nowhere."""
    kept = {v for v in values if v}
    return {v for v in kept if not (v == v.lower() and any(o != v and o.lower() == v for o in kept))}


def _own_video_ids(links: Iterable[str]) -> set[str]:
    return _drop_lowered(_video_id(link) for link in links)


def _link_problem(
    link: str, current, thread_url: Optional[str], known: Iterable[str] = (),
) -> Optional[str]:
    host, path, _query = _parts(link)
    if not host:
        return None
    shown = link if len(link) <= 80 else link[:77] + "..."

    site_host = _host(urlparse(current.site_url).hostname) if current.site_url else ""
    if site_host and (host == site_host or host.endswith("." + site_host)):
        return None

    repo_host, repo_path, _q = _parts(current.repo_url) if current.repo_url else ("", "", {})
    if repo_host and host == repo_host:
        owner = "/" + repo_path.strip("/").split("/")[0] if repo_path.strip("/") else ""
        if path == owner or path == repo_path or path.startswith(repo_path + "/"):
            return None

    video = _video_id(link)
    if video:
        video_ids = _own_video_ids(known)
        if video in video_ids:
            return None
        for own in video_ids:
            if own.lower() == video.lower():
                return f"{shown} has the video id in the wrong case; YouTube ids are case-sensitive and ours is {own}"
    else:
        mine = canonical_url(link)
        exact = _drop_lowered(canonical_url(own) for own in known)
        if mine in exact:
            return None
        for own in exact:
            if own.lower() == mine.lower():
                return f"{shown} has its letters in the wrong case; ours is {own}"

    if thread_url:
        thread_host, thread_path, _q = _parts(thread_url)
        if host == thread_host and thread_path and (path == thread_path or path.startswith(thread_path + "/")):
            return None

    if repo_host and host == repo_host:
        return f"{shown} is not the repository link {repo_host}{repo_path}"
    for own in (h for h in (site_host, repo_host) if h):
        if edit_distance(host, own) <= NEAR_MISS_DISTANCE:
            return f"{shown} looks like a misspelling of {own}"
    return f"{shown} is not one of this install's own links"


def _own_words(current) -> set[str]:
    """The single words the product goes by, long enough to test near misses
    against: its name, its site's name, its repo's owner and name, its handle."""
    words = {current.name, current.account_handle}
    if current.site_url:
        words.add(_host(urlparse(current.site_url).hostname).split(".")[0])
    if current.repo_url:
        words.update(_parts(current.repo_url)[1].strip("/").split("/")[:2])
    return {
        w for w in (str(word or "").strip().lower() for word in words)
        if len(w) >= NAME_MIN_CHARS and re.fullmatch(r"[a-z0-9]+", w)
    }


def _near_miss(word: str, own: str) -> bool:
    """A misspelling of ``own``: one edit away, or two when it still starts
    with the same letter (so "aardvark" is not read as "guaardvark")."""
    if word == own or word.startswith(own) or abs(len(word) - len(own)) > NEAR_MISS_DISTANCE:
        return False
    distance = edit_distance(word, own)
    return distance == 1 or (distance == NEAR_MISS_DISTANCE and word[0] == own[0])


def link_problems(text: Optional[str], *, thread_url: Optional[str] = None, current=None) -> list[str]:
    """What is wrong with the links and the product's name in ``text``, one
    readable line each; empty when nothing is.

    ``thread_url`` is where the text will be posted; a link back to it is
    allowed. ``current`` is the outreach profile (the saved one by default).
    """
    from backend.services.social_outreach import profile

    current = current or profile.load()
    text = text or ""
    problems: list[str] = []
    known = own_links(current)
    has_links = bool(current.site_url or current.repo_url or known)
    for link in links_in(text) if has_links else ():
        problem = _link_problem(link, current, thread_url, known)
        if problem and problem not in problems:
            problems.append(problem)

    own_words = _own_words(current)
    flagged: set[str] = set()
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if word in flagged or word in own_words:
            continue
        for own in own_words:
            if _near_miss(word, own):
                flagged.add(word)
                line = f"\"{word}\" looks like a misspelling of {own}"
                if not any(word in p for p in problems):
                    problems.append(line)
                break
    return problems


def draft_strings(text: Optional[str]) -> str:
    """The words of a stored draft that would be published. A share is kept
    as {title, body, link_url} and a reply as {draft, anchor, incoming_*};
    what other people wrote (the incoming comment) is not ours to check."""
    envelope = _json_dict(text)
    if envelope is None:
        return text or ""
    return "\n".join(str(envelope.get(k) or "") for k in ("title", "body", "draft", "link_url")).strip()


def post_text(row) -> str:
    """Everything of ``row`` that would be published."""
    return "\n".join(part for part in (row.posted_text or "", draft_strings(row.draft_text)) if part)


# --- the page, right before the submit step ----------------------------------

# Each script answers with one JSON object:
#   post_author   who wrote the post or video ("" when the page does not say)
#   me            the signed-in account, when the page shows it
#   box           {focused, in_comment, parent_author}: the focused text box,
#                 whether it sits under a comment, and who wrote that comment
#   authors       who wrote each comment on the page
#   thread        YouTube only: {authors, hidden}, the comments of the thread
#                 the box sits in, oldest first, and whether its replies are
#                 still folded away

_FOCUS_JS = r"""
  const up = (n) => n.parentElement || (n.getRootNode && n.getRootNode().host) || null;
  const focused = () => {
    let el = document.activeElement;
    while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement;
    return el && el !== document.body && el !== document.documentElement ? el : null;
  };
  const under = (el, test) => { for (let n = el; n; n = up(n)) { if (n.nodeType === 1 && test(n)) return n; } return null; };
  const every = (sel) => {
    const out = [];
    const visit = (root) => {
      for (const el of root.querySelectorAll(sel)) out.push(el);
      for (const el of root.querySelectorAll('*')) if (el.shadowRoot) visit(el.shadowRoot);
    };
    visit(document);
    return out;
  };
"""

# Reddit: the post and each comment carry their author as an attribute. The
# signed-in name is on the page only once the account menu was opened, so it
# is asked of Reddit from the page (/api/me.json, same session); the thread's
# JSON adds the comments the page has not drawn yet. Either read may fail
# without failing the check: the attributes on the page are what is required.
_REDDIT_PAGE_JS = "(async () => {" + _FOCUS_JS + r"""
  const tag = (n) => (n.tagName || '').toLowerCase();
  const post = every('shreddit-post')[0] || null;
  const authors = every('shreddit-comment').map((c) => c.getAttribute('author') || '').filter(Boolean);
  const el = focused();
  const parent = el ? under(el, (n) => tag(n) === 'shreddit-comment') : null;
  let me = '';
  for (const a of every('#user-drawer-content a[href^="/user/"], a#user-drawer-profile-link, [slot="user-drawer"] a[href^="/user/"]')) {
    const m = (a.getAttribute('href') || '').match(/^\/user\/([^\/?#]+)/);
    if (m) { me = m[1]; break; }
  }
  const get = async (path) => {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 6000);
    try {
      const r = await fetch(path, {credentials: 'include', signal: ctl.signal, headers: {Accept: 'application/json'}});
      return r.ok ? await r.json() : null;
    } catch (e) { return null; } finally { clearTimeout(timer); }
  };
  if (!me && /(^|\.)reddit\.com$/.test(location.hostname)) {
    const who = await get('/api/me.json');
    me = (who && who.data && who.data.name) || '';
  }
  let listed = false;
  const m = location.pathname.match(/^\/r\/[^\/]+\/comments\/[a-z0-9]+/);
  if (m) {
    const data = await get(m[0] + '/.json?limit=500&raw_json=1');
    const walk = (node) => {
      for (const child of ((node && node.data && node.data.children) || [])) {
        const d = child.data || {};
        if (child.kind === 't1' && d.author) authors.push(d.author);
        if (d.replies) walk(d.replies);
      }
    };
    if (Array.isArray(data) && data.length > 1) { listed = true; walk(data[1]); }
  }
  return JSON.stringify({
    url: location.href, me, listed,
    post_author: post ? (post.getAttribute('author') || '') : '',
    box: {focused: !!el, in_comment: !!parent, parent_author: parent ? (parent.getAttribute('author') || '') : ''},
    authors: [...new Set(authors)].slice(0, 500),
  });
})()"""

# YouTube: the owner under the player, and "@handle" beside each comment. A
# reply box is drawn inside the comment whose Reply was pressed, and a thread
# keeps its replies folded until they are opened.
_YOUTUBE_PAGE_JS = "(() => {" + _FOCUS_JS + r"""
  const text = (n) => ((n && (n.innerText || n.textContent)) || '').trim();
  const handle = (a) => { const m = ((a && a.getAttribute('href')) || '').match(/^\/(@[^\/?#]+)/); return m ? m[1] : ''; };
  const COMMENT = 'ytd-comment-view-model, ytd-comment-renderer';
  const by = (c) => { const a = c.querySelector('#author-text'); return handle(a) || text(a); };
  const owner = document.querySelector('ytd-video-owner-renderer ytd-channel-name a, ytd-video-owner-renderer a.yt-simple-endpoint[href^="/@"], #owner #channel-name a');
  const el = focused();
  const parent = el ? under(el, (n) => n.matches(COMMENT)) : null;
  const thread = el ? under(el, (n) => n.matches('ytd-comment-thread-renderer')) : null;
  const inThread = thread ? [...thread.querySelectorAll(COMMENT)].map(by) : [];
  const folded = !!thread && inThread.length < 2
    && !!thread.querySelector('ytd-comment-replies-renderer #more-replies, ytd-comment-replies-renderer #expander, #replies ytd-button-renderer');
  return JSON.stringify({
    url: location.href, me: '',
    post_author: handle(owner) || text(owner), post_author_name: text(owner),
    box: {focused: !!el, in_comment: !!parent, parent_author: parent ? by(parent) : ''},
    thread: {authors: inThread, hidden: folded},
    authors: [...new Set([...document.querySelectorAll(COMMENT)].map(by).filter(Boolean))].slice(0, 500),
  });
})()"""

# Facebook: the post names its author on its actions button, each comment on
# its own label, and the comment box names the account it posts as.
_FACEBOOK_PAGE_JS = "(() => {" + _FOCUS_JS + r"""
  const dialogs = [...document.querySelectorAll('[role="dialog"]')]
    .filter((d) => d.querySelector('[aria-label^="Actions for this post"]'));
  const root = dialogs.length ? dialogs[dialogs.length - 1] : document;
  const actions = root.querySelector('[aria-label^="Actions for this post by "]');
  const who = (a) => (a.getAttribute('aria-label') || '').replace(/^(Comment|Reply) by /, '')
    .replace(/\s+(about\s+)?(an?|\d+)\s+\w+\s+ago$/i, '').replace(/\s+to\s+.+'s comment$/i, '').trim();
  const COMMENT = '[role="article"][aria-label^="Comment by "], [role="article"][aria-label^="Reply by "]';
  const el = focused();
  const label = el ? (el.getAttribute('aria-label') || el.getAttribute('aria-placeholder') || '') : '';
  const as = label.match(/^(?:comment|answer|reply) as (.+)$/i);
  const parent = el ? under(el, (n) => n.matches(COMMENT)) : null;
  return JSON.stringify({
    url: location.href, me: as ? as[1].trim() : '',
    post_author: actions ? actions.getAttribute('aria-label').replace(/^Actions for this post by /, '').trim() : '',
    box: {focused: !!el, in_comment: !!parent || /^reply /i.test(label), parent_author: parent ? who(parent) : ''},
    authors: [...new Set([...root.querySelectorAll(COMMENT)].map(who).filter(Boolean))].slice(0, 500),
  });
})()"""

PAGE_SCRIPTS = {
    "reddit": (_REDDIT_PAGE_JS, True),
    "youtube": (_YOUTUBE_PAGE_JS, False),
    "facebook": (_FACEBOOK_PAGE_JS, False),
}
"""platform -> (script, whether it must be awaited)."""

_PAGE_TIMEOUT_S = 20.0


def read_page(platform: str) -> tuple[Optional[dict], str]:
    """What the agent browser's page says about who wrote what, or
    ``(None, why)`` when it cannot be read."""
    entry = PAGE_SCRIPTS.get((platform or "").strip().lower())
    if entry is None:
        return None, f"no page reader for {platform}"
    from backend.services.social_outreach.reddit_outreach import bidi_evaluate_json

    script, awaited = entry
    return bidi_evaluate_json(script, await_promise=awaited, timeout=_PAGE_TIMEOUT_S)


def judge_page(
    platform: Optional[str],
    action: Optional[str],
    page: Optional[dict],
    *,
    names: Iterable[str] = (),
    follow_up: bool = False,
    why_unread: str = "",
) -> Optional[Refusal]:
    """Decide from what ``read_page`` returned. ``names`` are the account's
    known names; the page's own signed-in name is added to them."""
    platform = (platform or "").strip().lower()
    action = (action or "").strip().lower()
    if action not in ANSWERS:
        return None
    if not isinstance(page, dict):
        return Refusal(AUTHOR_UNREADABLE, f"the page could not be read: {why_unread or 'no answer'}")
    me = norm_name(page.get("me"))
    if platform == "reddit" and not me:
        # The profile carries one handle for every platform, which need not
        # be the Reddit username; only the page says who is signed in there.
        return Refusal(AUTHOR_UNREADABLE, "the page did not say which Reddit account is signed in")
    ours = {norm_name(n) for n in names} | {me}
    ours.discard("")
    if not ours:
        return Refusal(AUTHOR_UNREADABLE, "neither the profile nor the page says which account is ours")

    box = page.get("box") if isinstance(page.get("box"), dict) else {}
    parent_author = norm_name(box.get("parent_author"))
    if platform == "youtube" and action == "reply":
        thread = page.get("thread") if isinstance(page.get("thread"), dict) else {}
        said = [a for a in (thread.get("authors") or [])]
        if not box.get("in_comment") or not said or not all(norm_name(a) for a in said):
            return Refusal(AUTHOR_UNREADABLE, "the text box is not under a comment thread whose authors can be read")
        if thread.get("hidden"):
            return Refusal(AUTHOR_UNREADABLE, "the replies under this comment are folded, so the newest one cannot be read")
        if norm_name(said[-1]) in ours:
            return Refusal(OWN_CONTENT, f"the newest comment in this thread is by {said[-1]}, which is this account")
        return None
    if box.get("in_comment"):
        if not parent_author:
            return Refusal(AUTHOR_UNREADABLE, "the comment this box answers shows no author")
        if parent_author in ours:
            return Refusal(OWN_CONTENT, f"the text box answers a comment by {box.get('parent_author')}, which is this account")
    elif action == "reply":
        return Refusal(AUTHOR_UNREADABLE, "the text box is not under the comment the reply answers")
    elif platform == "reddit" and not box.get("focused"):
        return Refusal(AUTHOR_UNREADABLE, "no text box holds the cursor, so what it answers is unknown")

    post_authors = {norm_name(page.get("post_author")), norm_name(page.get("post_author_name"))}
    post_authors.discard("")
    if not post_authors:
        return Refusal(AUTHOR_UNREADABLE, "the page shows no author for the post")
    if post_authors & ours:
        return Refusal(OWN_CONTENT, f"the post is by {page.get('post_author')}, which is this account")

    seen = [a for a in (page.get("authors") or []) if norm_name(a) in ours]
    if seen and not follow_up:
        return Refusal(ALREADY_REPLIED, f"the page shows a comment by {seen[0]}, which is this account")
    return None


def page_refusal(row) -> Optional[Refusal]:
    """Read the page the poster is about to submit on and refuse when it
    shows our own content, or does not show whose it is. Called with the text
    typed and the box still focused."""
    action = (row.action or "").strip().lower()
    if action not in ANSWERS:
        return None
    platform = (row.platform or "").strip().lower()
    page, why = read_page(platform)
    refusal = judge_page(
        platform, action, page,
        names=our_names(platform), follow_up=follow_up_allowed(row), why_unread=why,
    )
    if refusal:
        logger.warning("post guard: draft %s stopped at the submit step: %s (page: %s)", row.id, refusal.reason, page)
    return refusal
