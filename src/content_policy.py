"""Content suitability screening.

This library is browsed on a family television and carries a Kids category, so
adult material must not reach it. The Internet Archive is an open repository and
does host such items, several of them tagged as animation or cartoon, which is
precisely where a child would find them.

Screening is keyword-based over a title, its subject tags and its description.
That is blunt, and blunt is the right bias here: a wrongly excluded public-domain
film costs one entry out of hundreds, while a wrongly included one is on the
family TV under Animation.

IMDb's `isAdult` flag is applied separately during enrichment as a second gate.
"""

from __future__ import annotations

import re

# Matched as whole words against title, subjects and description.
_ADULT_TERMS = (
    r"porn\w*", r"xxx", r"erotic\w*", r"hardcore", r"softcore", r"nudie",
    r"nudist", r"nudity", r"striptease", r"stripper", r"burlesque",
    r"sexploitation", r"grindhouse", r"adults?[\s-]only", r"x[\s-]rated",
    r"blue movie", r"stag film", r"stag reel", r"smut", r"fetish",
    r"bdsm", r"orgy", r"orgies", r"brothel", r"prostitut\w*",
)
_ADULT_RE = re.compile(r"(?<![\w])(?:" + "|".join(_ADULT_TERMS) + r")(?![\w])", re.IGNORECASE)

# Phrases that look adult but are ordinary in film metadata.
_ALLOWLIST_RE = re.compile(
    r"\b(sex(ual)? education|sex hygiene|social hygiene|anti[\s-]?prostitution)\b",
    re.IGNORECASE)


# Live-TV screening needs more than the keyword list above. An adult channel is
# usually named after its brand, which contains none of those words, and the
# aggregators label the whole category rather than the channel. Both are checked
# because either alone misses: iptv-org's group is "XXX", while a channel picked
# up from an uncategorised index carries only its brand name.
_ADULT_GROUPS = frozenset({
    "xxx", "adult", "adults", "porn", "erotic", "erotica", "18", "18plus",
    "for-adults", "adult-channels",
})

# Brands whose entire output is pornographic. Matched as whole words against the
# channel name. Kept deliberately short and specific: every entry here is a
# channel that exists in public aggregator lists, not a guess.
_ADULT_BRANDS = (
    r"brazzers", r"penthouse", r"playboy", r"hustler", r"vivid(?:\s?tv)?",
    r"dorcel", r"private\s?tv", r"redlight", r"red\s?light\s?hd",
    r"sextreme", r"sexy\s?hot", r"venus\s?tv", r"blue\s?hustler",
    r"dusk\s?tv", r"passion\s?(?:tv|xxx)", r"eroxxx", r"leo\s?tv",
    r"barely\s?legal", r"naked\s?news", r"babes?\s?tv", r"pink\s?erotic",
    r"french\s?lover", r"hot\s?xxx", r"extasy\s?tv", r"sct\s?erotic",
    r"o[\s-]?la[\s-]?la", r"visit[\s-]?x", r"daring\s?tv", r"sexstation",
)
_ADULT_BRAND_RE = re.compile(
    r"(?<![\w])(?:" + "|".join(_ADULT_BRANDS) + r")(?![\w])", re.IGNORECASE)


def adult_channel_reason(name: str, group_slug: str = "", tags=()) -> str:
    """Return why a LIVE channel reads as adult, or '' if it does not.

    Three independent signals, because no one of them is sufficient:
      * the aggregator's own category (iptv-org files these under "XXX"),
      * a known pornographic brand in the channel name,
      * the generic keyword list used for the film library.
    """
    # Group titles are compound in the aggregator feeds ("Movies;Series" comes
    # through as "movies-series"), so every token is checked, not the whole slug.
    slug = (group_slug or "").strip().lower()
    for token in [slug] + slug.split("-"):
        if token in _ADULT_GROUPS:
            return f"category '{token}'"
    for t in tags or ():
        if str(t).strip().lower() in _ADULT_GROUPS:
            return f"tag '{t}'"
    brand = _ADULT_BRAND_RE.search(name or "")
    if brand:
        return f"brand '{brand.group(0).lower()}'"
    return adult_reason(name)


def adult_reason(*fields: str) -> str:
    """Return the matched term if anything reads as adult material, else ''."""
    haystack = " ".join(f for f in fields if f)
    if not haystack:
        return ""
    if _ALLOWLIST_RE.search(haystack):
        return ""
    match = _ADULT_RE.search(haystack)
    return match.group(0).lower() if match else ""


def is_adult(*fields: str) -> bool:
    return bool(adult_reason(*fields))


# --- legally unclear streams --------------------------------------------------
# Owner's rule (spec section 28): "For legally unclear content: EXCLUDE FROM
# PLAYBACK." Two signals, both specific, neither a guess about a broadcaster:
#   * the "channel" is named after an IPTV playlist / reseller brand rather
#     than a broadcaster - it says nothing about what it carries or who owns it;
#   * the host advertises that it relays paid content.
# "M3U World 4K" at m3uworld4k.paid4k.workers.dev arrived filed under
# Bangladesh at 360p and was published there. Kept deliberately narrow: a
# broadcaster's own name on an unfamiliar host is not, by itself, a finding.
_RESELLER_NAME_RE = re.compile(
    r"(?<![\w])(?:m3u\s*world|iptv\s*(?:world|smarters|premium|pro)|premium\s*iptv|"
    r"paid\s*iptv)(?![\w])", re.IGNORECASE)
_PAID_HOST_RE = re.compile(r"(?:^|[.-])paid(?:\d*k|iptv)?[.-]", re.IGNORECASE)


# Subscription networks ("do not redistribute stolen premium channels"). These
# are sold through pay-TV operators; the same brands DO appear legitimately on
# their own hosts and on free ad-supported services (Pluto TV, Samsung TV Plus),
# so the brand alone decides nothing. What decides is a brand like this coming
# through a third-party relay: a Bangladeshi OTT's open server carrying HBO or
# Sky Nature is not the rights holder distributing it.
_PREMIUM_BRAND_RE = re.compile(
    r"(?<![\w])(?:hbo|espn\d*|fox\s?sports?|fox\s?news|fox\s?business|bein\s?sports?|"
    r"sky\s?(?:sports?|cinema|nature|atlantic|news|witness|crime|documentaries|history|max|one|kids)|"
    r"star\s?sports?|willow|nfl\s?network|disney(?:\s?(?:junior|channel|xd))?|cartoon\s?network|"
    r"nickelodeon|nick\s?jr|teennick|comedy\s?central|fx|lifetime|hgtv|discovery|"
    r"axs\s?tv|golf\s?channel|marquee\s?sports|cnn|ms\s?now|msnbc|cp24|sony\s?(?:ten|sports?|six)|"
    r"ptv\s?sports|ten\s?sports|sports?\s?18|eurosport|dazn|supersport)(?![\w])", re.IGNORECASE)
# Third-party relays seen carrying such brands: Bangladeshi OTT edge servers and
# personal Cloudflare-worker restreams. Not broadcasters, not FAST platforms.
_RELAY_HOST_RE = re.compile(
    r"(?:^|\.)(?:aynaott\.com|aynascope\.net|jagobd\.com\.bd|ncare\.live|"
    r"chowdhury-shaheb\.com)$|\.workers\.dev$", re.IGNORECASE)


# Free personal app-hosting platforms. A broadcaster distributes its linear
# channel from its own domain or its CDN's, not from a free-tier serverless
# account; what arrives from one of these is somebody re-streaming somebody
# else's channel - "wapa-updater.onrender.com" refreshing WAPA-TV's tokens,
# "cloudplay-sonyliv.pages.dev" serving Sony SAB, Bulgarian pay sports on
# "cdn.bulgariatv.workers.dev". Measured on 14 December: every published stream
# on these hosts (21) was a relay of a commercial channel.
_PERSONAL_APP_HOST_RE = re.compile(
    r"(?:^|\.)(?:workers\.dev|pages\.dev|vercel\.app|netlify\.app|onrender\.com|"
    r"herokuapp\.com|glitch\.me|deno\.dev|repl\.co|replit\.app|github\.io|"
    r"fly\.dev|railway\.app|koyeb\.app)$", re.IGNORECASE)


def legally_unclear_reason(name: str, url: str = "") -> str:
    """Why a live stream is excluded as legally unclear, or '' when it is not."""
    if _RESELLER_NAME_RE.search(name or ""):
        return "named after an IPTV playlist brand, not a broadcaster"
    from urllib.parse import urlparse
    host = (urlparse(url or "").hostname or "")
    if _PAID_HOST_RE.search(host):
        return f"served from a host that advertises paid content ({host})"
    if _PERSONAL_APP_HOST_RE.search(host):
        return f"re-streamed from a personal app-hosting account ({host}), not the broadcaster"
    if _PREMIUM_BRAND_RE.search(name or "") and _RELAY_HOST_RE.search(host):
        return f"subscription network relayed by a third party ({host})"
    return ""
