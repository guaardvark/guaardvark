"""How an outreach post may reach each platform, declared in one table.

Every draft waits for a person's approval; nothing posts on a grade alone.
What happens after the approval depends on the platform's ``mode``:

``WATCHED``  Reddit, YouTube, Facebook. The agent browser posts there, where
             the Agent Screen shows it. Approved drafts are a queue
             (watched_post): they post one at a time, spaced by the posting
             limits, with nobody pressing anything. A YouTube account
             connected for comments posts through the official API instead
             (api_post).
``BOT``      Discord. The Discord bot plugin sends approved replies through
             the bot API, claiming each one through /claim and /submit.
``REFUSED``  X (Twitter) and LinkedIn. Both forbid driving an account with
             browser automation, which is the only way outreach could post
             there, so outreach never does: a draft is refused when it is
             created or approved, and a URL on them is not scouted. A person's
             own LinkedIn posts go through the official API instead, as a
             connection under Accounts (connections/providers/linkedin.py).

A WATCHED platform that declares ``sign_in`` is listed in the Accounts dialog
page: connecting it is signing the agent browser in (browser_accounts.py).

A platform missing from the table (an "internal" note, for one) has no poster;
its approved drafts are left alone. Platform names are compared lowercased.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

WATCHED = "watched"
BOT = "bot"
REFUSED = "refused"


@dataclass(frozen=True)
class BrowserSignIn:
    """How the agent browser signs in to a platform, and how to tell it is."""
    # The page the person signs in on, opened in the agent browser.
    url: str
    # The cookie domain and the cookies that exist only while signed in.
    cookie_host: str
    session_cookies: tuple[str, ...]


@dataclass(frozen=True)
class PlatformPolicy:
    mode: str
    label: str
    # Actions a poster here handles on the platform; empty when nothing posts.
    actions: tuple[str, ...] = ()
    # Hosts that belong to the platform, for refusing a URL on a REFUSED one.
    hosts: tuple[str, ...] = ()
    # Why nothing posts here, shown wherever a REFUSED draft is turned away.
    refusal: str = ""
    # Set for a WATCHED platform the Accounts dialog lists.
    sign_in: Optional[BrowserSignIn] = None

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "label": self.label,
            "actions": list(self.actions),
            "refusal": self.refusal or None,
        }


_X_REFUSAL = (
    "Guaardvark does not post to X. X suspends accounts driven by browser "
    "automation, and the agent browser is the only way this install could post there."
)
_LINKEDIN_REFUSAL = (
    "Outreach does not post to LinkedIn. LinkedIn's terms forbid bots and browser "
    "automation on member accounts, so the agent browser never posts or replies "
    "there. To post to your own LinkedIn, connect it under Accounts on the Outreach page: that "
    "uses LinkedIn's official API, and each post waits for your approval."
)

POLICIES: dict[str, PlatformPolicy] = {
    # YouTube is left out of sign_in: its panel in the Accounts dialog is the
    # official API connection, and a second YouTube panel would read as a duplicate.
    "reddit": PlatformPolicy(
        WATCHED, "Reddit", actions=("comment", "share", "post"),
        sign_in=BrowserSignIn("https://www.reddit.com/login/", "reddit.com", ("reddit_session",)),
    ),
    "youtube": PlatformPolicy(WATCHED, "YouTube", actions=("comment", "reply")),
    "facebook": PlatformPolicy(
        WATCHED, "Facebook", actions=("comment", "post"),
        sign_in=BrowserSignIn("https://www.facebook.com/login/", "facebook.com", ("c_user", "xs")),
    ),
    "discord": PlatformPolicy(BOT, "Discord", actions=("comment",)),
    "x": PlatformPolicy(REFUSED, "X", hosts=("x.com", "twitter.com"), refusal=_X_REFUSAL),
    "twitter": PlatformPolicy(REFUSED, "X", hosts=("x.com", "twitter.com"), refusal=_X_REFUSAL),
    "linkedin": PlatformPolicy(REFUSED, "LinkedIn", hosts=("linkedin.com",), refusal=_LINKEDIN_REFUSAL),
}


def _key(platform: Optional[str]) -> str:
    return (platform or "").strip().lower()


def policy_for(platform: Optional[str]) -> Optional[PlatformPolicy]:
    return POLICIES.get(_key(platform))


def label_for(platform: Optional[str]) -> str:
    policy = policy_for(platform)
    return policy.label if policy else (platform or "")


def refusal_for(platform: Optional[str]) -> Optional[str]:
    """Why nothing posts to ``platform``, or None when it is not REFUSED."""
    policy = policy_for(platform)
    return policy.refusal if policy and policy.mode == REFUSED else None


def platforms_in(mode: str) -> tuple[str, ...]:
    return tuple(name for name, policy in POLICIES.items() if policy.mode == mode)


def posts(platform: Optional[str], action: Optional[str]) -> bool:
    """Whether a poster here handles ``action`` on ``platform``."""
    policy = policy_for(platform)
    return bool(policy) and _key(action) in policy.actions


def after_approval(platform: Optional[str]) -> str:
    """What happens to an approved draft on ``platform``, in words for the person."""
    policy = policy_for(platform)
    if policy and policy.mode == WATCHED:
        return (
            "It is in the posting queue and posts on its own, one draft at a "
            "time, as the posting limits allow. Use Post now to move it ahead of the queue."
        )
    if policy and policy.mode == BOT:
        return f"The {policy.label} bot sends it on its next poll."
    return "Nothing here posts it."


def refusal_for_url(url: Optional[str]) -> Optional[str]:
    """The refusal of the REFUSED platform ``url`` is on, or None."""
    from backend.utils.hosts import host_matches

    host = urlparse(url or "").hostname
    for policy in POLICIES.values():
        if policy.mode == REFUSED and host_matches(host, *policy.hosts):
            return policy.refusal
    return None


def to_dict() -> dict:
    """The table as the status route and the pages read it."""
    return {name: policy.to_dict() for name, policy in POLICIES.items()}
