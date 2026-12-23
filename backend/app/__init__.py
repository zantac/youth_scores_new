import logging
import os
import posixpath
import re

import sentry_sdk
from sentry_sdk.integrations.flask import FlaskIntegration
from flask import Flask, abort, jsonify, redirect, request, send_from_directory
from flask_compress import Compress

from app.config import CONFIGS
from app.extensions import db, migrate, limiter

# Gzip responses over ~500 bytes (JSON feed + static JS/CSS). Shared instance,
# bound to the app in create_app() like the other extensions.
compress = Compress()


# ── Social-preview (Open Graph) tags for a shared competition link ────────────
# The site is a static export: every page ships the one generic card, so a shared
# /competition link previews the same site-wide blurb on WhatsApp/Facebook. Since
# Flask serves the HTML, we can rewrite that page's tags per request from the
# ?id= (competition) and ?tab= (matches/standings/…) so the preview names the
# competition + age and the specific tab. Crawlers don't run JS, so this must be
# in the served HTML — client metadata wouldn't reach them.
_SHARE_TAB_AR = {
    "matches":   "جدول المباريات و النتائج",
    "standings": "جدول الترتيب",
    "teams":     "الفرق",
    "stats":     "الإحصائيات",
}
# Legacy numeric tabs (?tab=0..3) that may still be shared around.
_SHARE_TAB_ORDER = ["matches", "standings", "teams", "stats"]

# The stats tab's sub-tabs (?tab=stats&stat=…) each get their own description.
_SHARE_STAT_AR = {
    "overview":    "إحصائيات عامة",
    "scorers":     "قائمة الهدافين",
    "assists":     "قائمة صنّاع الأهداف",
    "cleansheets": "الشباك النظيفة",
    "cards":       "البطاقات",
    "penalties":   "ضربات الجزاء",
}
_SHARE_STAT_ORDER = ["overview", "scorers", "assists", "cleansheets", "cards", "penalties"]


def _competition_share_meta(competition_id: int, tab: str | None,
                            stat: str | None = None) -> dict | None:
    """Arabic title (name - age - sector - season) + the tab's description for the
    card, or None when the competition doesn't exist. The season is included since
    every tab (matches / standings / stats) shows that season's data. On the stats
    tab, an optional ``stat`` sub-tab (scorers / assists / …) refines the description."""
    from app.extensions import db
    from app.models import AgeGroup, Competition, Season

    comp = db.session.get(Competition, competition_id)
    if comp is None:
        return None
    name = (comp.name_ar or comp.name_en or "بطولة").strip()
    age = ""
    if comp.age_group_id:
        ag = db.session.get(AgeGroup, comp.age_group_id)
        if ag:
            age = (ag.name_ar or ag.name_en or "").strip()
    sector = (comp.sector_ar or comp.sector_en or "").strip()
    season = ""
    season_obj = db.session.get(Season, comp.season_id) if comp.season_id else None
    if season_obj:
        season = (season_obj.name_ar or season_obj.name_en or "").strip()
    title = " - ".join(p for p in (name, age, sector, season) if p) or name

    key = (tab or "matches").lower()
    if key.isdigit():
        i = int(key)
        key = _SHARE_TAB_ORDER[i] if 0 <= i < len(_SHARE_TAB_ORDER) else "matches"
    desc = _SHARE_TAB_AR.get(key, _SHARE_TAB_AR["matches"])
    # On the stats tab, name the specific sub-tab (scorers, assists, …).
    if key == "stats" and stat:
        s = stat.lower()
        if s.isdigit():
            i = int(s)
            s = _SHARE_STAT_ORDER[i] if 0 <= i < len(_SHARE_STAT_ORDER) else ""
        desc = _SHARE_STAT_AR.get(s, desc)
    # The competition page is typed SportsEvent; a league has no single venue, so
    # its location is the geographic sector (else the country) and its dates are the
    # season's. Season dates are NOT NULL, so a valid Event is always produced.
    event = _event_fields(
        season_obj.start_date if season_obj else None,
        location=sector or "مصر",
        end=season_obj.end_date if season_obj else None,
        status="scheduled", organizer=name,
    )
    return {"title": title, "description": desc, "event": event}


def _competition_team_share_meta(competition_id: int, team_id: int) -> dict | None:
    """A team viewed inside a competition (…/competition?id=&team=): title is the
    team's name in that competition + the season, description is the competition +
    age, image is the club crest. None when either doesn't exist."""
    from app.extensions import db
    from app.models import AgeGroup, Club, Competition, CompetitionTeam, Season, Team

    comp = db.session.get(Competition, competition_id)
    team = db.session.get(Team, team_id)
    if comp is None or team is None:
        return None
    club = db.session.get(Club, team.club_id) if team.club_id else None
    club_name = (club.name_ar or club.name_en or "").strip() if club else ""
    # The club is the identity (players register under it), so it leads the title;
    # the academy/sponsor second name the team plays under in this competition
    # follows it — matching the in-app team hero. Drop the second name when it just
    # repeats the club, or fall back to whichever one exists.
    ct = CompetitionTeam.query.filter_by(
        competition_id=competition_id, team_id=team_id).first()
    second = ((ct.name_ar or ct.name_en).strip() if ct and (ct.name_ar or ct.name_en) else "")
    if club_name and second and second != club_name:
        name = f"{club_name} - {second}"
    else:
        name = club_name or second or "فريق"

    season = ""
    if comp.season_id:
        s = db.session.get(Season, comp.season_id)
        if s:
            season = (s.name_ar or s.name_en or "").strip()
    comp_name = (comp.name_ar or comp.name_en or "").strip()
    age = ""
    if comp.age_group_id:
        ag = db.session.get(AgeGroup, comp.age_group_id)
        if ag:
            age = (ag.name_ar or ag.name_en or "").strip()
    return {
        "title": name,
        "description": " - ".join(p for p in (comp_name, age, season) if p),
        "image": _card_logo(club.logo_url) if club else "",
        "image_is_logo": True,
    }


def _match_share_meta(match_id: int) -> dict | None:
    """A shared match link (…/match?id=): title is the two teams (with the score
    once it's played), description is the competition + age (+ round), image is the
    home club crest. None when the match doesn't exist."""
    from app.extensions import db
    from app.models import AgeGroup, Club, CompetitionTeam, Match, Team, codes

    m = db.session.get(Match, match_id)
    if m is None or m.deleted_at is not None:
        return None
    comp = m.stage.competition if m.stage else None

    def _team_name(team_id: int) -> str:
        # The club is the identity; the academy/sponsor second name it plays under
        # in this competition follows in parentheses — mirrors the fixtures list,
        # which shows both. Falls back to just the club when there's no alias.
        t = db.session.get(Team, team_id)
        club = db.session.get(Club, t.club_id) if t and t.club_id else None
        club_name = (club.name_ar or club.name_en or "فريق").strip() if club else "فريق"
        alt = ""
        if comp is not None:
            ct = CompetitionTeam.query.filter_by(
                competition_id=comp.id, team_id=team_id).first()
            if ct and (ct.name_ar or ct.name_en):
                alt = (ct.name_ar or ct.name_en).strip()
        return f"{club_name} ({alt})" if alt and alt != club_name else club_name

    home = _team_name(m.home_team_id)
    away = _team_name(m.away_team_id)
    played = (m.status == codes.MATCH_STATUS_COMPLETED
              and m.home_score is not None and m.away_score is not None)
    title = (f"{home} {m.home_score} - {m.away_score} {away}"
             if played else f"{home} × {away}")

    comp_name = (comp.name_ar or comp.name_en or "").strip() if comp else ""
    age = ""
    if comp and comp.age_group_id:
        ag = db.session.get(AgeGroup, comp.age_group_id)
        if ag:
            age = (ag.name_ar or ag.name_en or "").strip()
    week = (m.week or "").strip()
    round_lbl = f"الجولة {week}" if week else ""
    description = " - ".join(p for p in (comp_name, age, round_lbl) if p)

    home_team = db.session.get(Team, m.home_team_id)
    home_club = db.session.get(Club, home_team.club_id) if home_team and home_team.club_id else None
    image = _card_logo(home_club.logo_url) if home_club else ""

    # Event JSON-LD: startDate + a location are what Google requires. Resolve the
    # location from the best signal we have — the linked venue, its free-text name,
    # then the competition's geographic sector — falling back to the country so the
    # field is never empty. A TBD (dateless) fixture yields no event (start is None).
    from datetime import timedelta

    venue_name, venue_url = "", None
    if m.venue is not None:
        venue_name = (m.venue.name_ar or m.venue.name_en or "").strip()
        venue_url = (m.venue.url or "").strip() or None
    if not venue_name:
        venue_name = (m.venue_ar or m.venue_en or "").strip()
    if not venue_name and comp is not None:
        venue_name = (comp.sector_ar or comp.sector_en or "").strip()
    start = m.match_date
    event = _event_fields(
        start, location=venue_name or "مصر", location_url=venue_url,
        end=start + timedelta(hours=2) if start else None,
        status=m.status, competitors=[home, away],
        organizer=comp_name or "Youth Scores",
    )

    return {"title": title, "description": description, "image": image,
            "image_is_logo": True, "event": event}


def _match_share_page(index_abs: str, item_id: int | None = None):
    """Match preview: the two teams (+ score once played), competition + age.

    ``item_id`` serves the /match/<id> path form; falls back to ?id= for the
    legacy query form."""
    from flask import request

    try:
        mid = item_id if item_id is not None else int(request.args.get("id", ""))
        meta = _match_share_meta(mid)
    except (TypeError, ValueError):
        return None
    return _render_share_page(index_abs, meta, schema_type="SportsEvent")


def _abs_url(base: str, raw: str | None) -> str | None:
    """Absolutize an image URL for OG tags: pass http(s) through, prefix a
    same-origin ``/uploads/…`` path with the request base, else give up (None)."""
    if not raw:
        return None
    raw = raw.strip()
    if raw.startswith(("http://", "https://")):
        return raw
    if raw.startswith("/"):
        return base + raw
    return None


def _card_logo(raw: str | None) -> str:
    """Make a club crest safe as a social-share image. Club logos are transparent
    PNGs on Cloudinary, which WhatsApp renders as a blank/black box (a desktop
    client tolerates them, so the same link previews fine there). Flatten onto a
    white background, pad to a square, force an opaque format and bound the size.

    A no-op for a non-Cloudinary URL or one already carrying transformation flags,
    so it's safe to wrap any logo. Returns "" for an empty logo (→ the app-icon
    fallback in _render_share_page)."""
    raw = (raw or "").strip()
    if not raw:
        return ""
    marker = "/image/upload/"
    at = raw.find(marker)
    if at == -1 or "res.cloudinary.com" not in raw:
        return raw
    after = at + len(marker)
    first_seg = raw[after:].split("/", 1)[0]
    if "f_jpg" in first_seg or "c_pad" in first_seg or "b_" in first_seg:
        return raw  # already transformed
    return raw[:after] + "f_jpg,q_auto,c_pad,b_white,w_600,h_600/" + raw[after:]


def _og_sig(url: str) -> str:
    """A short HMAC over an /og-image source URL. The proxy only fetches a URL
    that carries a matching signature, so it can serve *only* the logo URLs WE
    emitted in our own OG tags — never an arbitrary attacker-supplied one. This is
    what stops the (public, unauthenticated) endpoint being an SSRF / open-proxy."""
    import hashlib
    import hmac

    from flask import current_app

    secret = current_app.config.get("SECRET_KEY") or ""
    if isinstance(secret, str):
        secret = secret.encode()
    return hmac.new(secret, url.encode(), hashlib.sha256).hexdigest()[:32]


def _og_image_url(base: str, raw: str | None) -> str | None:
    """The final share-card image URL for a club crest. A Cloudinary crest keeps
    its inline-flattened Cloudinary URL (served by their CDN — see _card_logo);
    every other source (365scores / filgoal links, Railway uploads) is routed
    through /og-image (with a signature, so only our own logo URLs are fetchable),
    which flattens it into an opaque, padded JPEG so it isn't dropped or shown as a
    blank box on mobile. None for no logo."""
    from urllib.parse import quote

    raw = (raw or "").strip()
    if not raw:
        return None
    if "res.cloudinary.com" in raw:
        return _abs_url(base, raw)  # already opaque + on the CDN
    if raw.startswith(("http://", "https://")):
        absu = raw
    elif raw.startswith("/"):
        absu = base + raw
    else:  # a bare filename from a Railway upload → the /uploads/ route
        absu = f"{base}/uploads/{raw}"
    return f"{base}/og-image?u={quote(absu, safe='')}&s={_og_sig(absu)}"


# JSON-LD structured data gives crawlers real machine-readable content (rich-result
# eligible) that a client-rendered shell otherwise lacks — the payoff-amplifier for
# the path-route sitemap. Each _*_share_page passes its schema.org @type (SportsEvent
# for match/competition, SportsTeam, SportsOrganization, Person, NewsArticle).

# schema.org @types that are Event subtypes. Google validates these against the
# Event rich-result spec, which treats startDate + location as REQUIRED — a
# SportsEvent missing either is reported as a critical error in Search Console.
_EVENT_TYPES = {"Event", "SportsEvent"}

# Our internal match status → schema.org eventStatus IRI. Anything unmapped
# (e.g. "live") is a scheduled event as far as search engines care.
_EVENT_STATUS = {
    "scheduled": "https://schema.org/EventScheduled",
    "live":      "https://schema.org/EventScheduled",
    "completed": "https://schema.org/EventScheduled",
    "finished":  "https://schema.org/EventScheduled",
    "postponed": "https://schema.org/EventPostponed",
    "cancelled": "https://schema.org/EventCancelled",
}


def _event_fields(
    start, *, location: str, location_url: str | None = None, end=None,
    status: str | None = None, competitors: list[str] | None = None,
    organizer: str | None = None,
) -> dict:
    """Build the schema.org Event properties a SportsEvent needs. ``startDate`` and
    ``location`` are the two Google treats as required (their absence is the
    critical Search Console error); ``endDate``, ``eventStatus``, ``competitor`` /
    ``performer`` and ``organizer`` are recommended and added when supplied.

    Returns {} when ``start`` is None — the signal for _jsonld_script to omit the
    Event block entirely rather than emit an invalid one, since a TBD fixture has
    no schedulable date. ``start``/``end`` are date or datetime (isoformat'd)."""
    if start is None:
        return {}
    place = {"@type": "Place", "name": location, "address": location}
    if location_url:
        place["url"] = location_url
    fields: dict = {
        "startDate": start.isoformat(),
        "location": place,
        "eventStatus": _EVENT_STATUS.get(status or "", "https://schema.org/EventScheduled"),
    }
    if end is not None:
        fields["endDate"] = end.isoformat()
    if competitors:
        teams = [{"@type": "SportsTeam", "name": n} for n in competitors]
        # `competitor` is the correct SportsEvent property; `performer` is what
        # Google's generic Event rich-result looks for — emit both so neither the
        # semantics nor the Search Console recommendation is left unmet.
        fields["competitor"] = teams
        fields["performer"] = teams
    if organizer:
        fields["organizer"] = {"@type": "Organization", "name": organizer}
    return fields


def _jsonld_script(schema_type: str, meta: dict, url: str, image: str) -> str:
    """A schema.org JSON-LD <script> for this item: name, url, and (when present)
    image + description. For an Event @type it also folds in ``meta["event"]`` (the
    startDate / location / … from _event_fields); with no event data an Event would
    be invalid, so the block is skipped entirely. json.dumps handles string
    escaping; the </ -> <\\/ pass prevents a `</script>` breakout from any value."""
    import json

    event = meta.get("event") or {}
    if schema_type in _EVENT_TYPES and not event:
        return ""  # an Event without startDate + location is invalid — omit it
    obj = {
        "@context": "https://schema.org",
        "@type": schema_type,
        "name": meta["title"],
        "url": url,
    }
    if image:
        obj["image"] = image
    description = meta.get("search_description") or meta.get("description")
    if description:
        obj["description"] = description
    obj.update(event)
    # Extra type-specific properties (e.g. a player's memberOf club).
    obj.update(meta.get("jsonld_extra") or {})
    raw = json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")
    return f'<script type="application/ld+json">{raw}</script>'


def _inject_share_meta(
    html_text: str, meta: dict, url: str, image: str,
    og_type: str = "website", schema_type: str | None = None,
    image_dims: tuple[int, int] | None = None, large_image: bool = False,
    canonical: str | None = None, jsonld_image: str | None = None,
) -> str:
    """Point the served card at this item: rewrite the generic <title>/description
    (for the browser tab + plain scrapers), add the OG + Twitter tags the social
    crawlers read, and — when schema_type is given — a JSON-LD structured-data
    block so search engines get real content from the client-rendered shell.

    ``canonical`` adds <link rel="canonical"> (path-route entity pages, so ?tab=
    variants and the no-trailing-slash form fold into one URL). ``jsonld_image``
    overrides the image in the JSON-LD only: pass "" when ``image`` is just the
    app-icon fallback, so a Person isn't described with the site logo."""
    import html as _h
    import re

    t = _h.escape(meta["title"])
    d = _h.escape(meta.get("description") or "")
    # Search engines get a fuller sentence when there is one; the social card keeps
    # its short (or deliberately absent) description.
    search_d = _h.escape(meta.get("search_description") or "")
    u, img = _h.escape(url), _h.escape(image)
    # These previews target an Arabic (RTL) audience, but WhatsApp/Telegram/Facebook
    # infer a card's text direction from its first strong character. A title that
    # opens with a Latin word (e.g. an academy's English name) is then laid out LTR
    # and its Arabic phrases read in a jumbled visual order. A leading RLM (U+200F)
    # forces an RTL base so mixed Arabic/Latin titles render in the right order.
    rlm = chr(0x200F)  # RIGHT-TO-LEFT MARK, forces RTL base direction
    t = rlm + t
    if d:
        d = rlm + d
    # A real photo (news cover, player/coach shot) fills the wide card nicely, so
    # ask for the large layout; a padded square logo or the app-icon fallback
    # looks better in the small square card. og:image:width/height (emitted right
    # after og:image, which they qualify) let a crawler render the image on its
    # first scrape instead of showing a blank card while it fetches the bytes.
    card = "summary_large_image" if large_image else "summary"
    tags = [
        f'<meta property="og:type" content="{_h.escape(og_type)}"/>',
        f'<meta property="og:site_name" content="Youth Scores"/>',
        f'<meta property="og:title" content="{t}"/>',
        f'<meta property="og:url" content="{u}"/>',
        f'<meta property="og:image" content="{img}"/>',
    ]
    if image_dims:
        w, h = image_dims
        tags.append(f'<meta property="og:image:width" content="{int(w)}"/>')
        tags.append(f'<meta property="og:image:height" content="{int(h)}"/>')
    tags += [
        f'<meta property="og:locale" content="ar_AR"/>',
        f'<meta name="twitter:card" content="{card}"/>',
        f'<meta name="twitter:title" content="{t}"/>',
        f'<meta name="twitter:image" content="{img}"/>',
    ]
    # Some items (e.g. clubs) are just a name + logo — no description. Omit the
    # description tags entirely then, so no generic blurb leaks into the card.
    if d:
        tags.append(f'<meta property="og:description" content="{d}"/>')
        tags.append(f'<meta name="twitter:description" content="{d}"/>')
    # Let Google show a large thumbnail (e.g. a player's photo) beside the result;
    # without this it may fall back to a small one or none.
    tags.append('<meta name="robots" content="max-image-preview:large"/>')
    if canonical:
        tags.append(f'<link rel="canonical" href="{_h.escape(canonical)}"/>')
    if schema_type:
        ld_image = image if jsonld_image is None else jsonld_image
        tags.append(_jsonld_script(schema_type, meta, url, ld_image))
    html_text = re.sub(r"<title>.*?</title>", f"<title>{t}</title>", html_text, count=1, flags=re.S)
    html_text = re.sub(
        r'<meta\s+name="description"[^>]*/?>',
        lambda _m: f'<meta name="description" content="{search_d or d}"/>',
        html_text, count=1,
    )
    return html_text.replace("</head>", "".join(tags) + "</head>", 1)


def _upload_image_dims(image_url: str) -> tuple[int, int] | None:
    """Pixel size of a same-origin ``/uploads/<name>`` share image, read from the
    file header on disk — cheap, since PIL's Image.open only parses the header, and
    no network hit. None for a remote (S3 / CDN / Cloudinary) URL or any unreadable
    file, so the og:image:width/height hints are simply omitted in those cases."""
    import os
    from urllib.parse import unquote, urlsplit

    from flask import current_app
    from PIL import Image

    path = urlsplit(image_url).path
    marker = "/uploads/"
    i = path.rfind(marker)
    if i == -1:
        return None
    name = os.path.basename(unquote(path[i + len(marker):]))  # strip any traversal
    folder = current_app.config.get("UPLOAD_FOLDER")
    if not folder or not name:
        return None
    fp = os.path.join(folder, name)
    if not os.path.isfile(fp):
        return None
    try:
        with Image.open(fp) as im:
            return im.size
    except Exception:  # noqa: BLE001 - a broken/unreadable file just skips the hint
        return None


_CANONICAL_ENTITY_RE = re.compile(
    r"/(match|club|competition|team|player|coach|venue)/(\d+)/?"
)


def _canonical_entity_url(base: str, path: str) -> str | None:
    """The canonical URL for a /<entity>/<id> path-route page: always the
    trailing-slash form the sitemap lists, with no query string (so ?tab=/?stat=
    variants fold into one indexed page). None for any other path."""
    m = _CANONICAL_ENTITY_RE.fullmatch(path or "")
    if not m:
        return None
    return f"{base}/{m.group(1)}/{m.group(2)}/"


def _canonical_static_url(base: str, path: str) -> str | None:
    """The canonical URL for an indexable top-level page (the ones the sitemap
    lists), query-free and in the sitemap's spelling. None for any other path."""
    from app.services.sitemap import STATIC_PATHS

    page = (path or "").strip("/")
    if page not in STATIC_PATHS:
        return None
    return f"{base}/{page}/" if page else f"{base}/"


def _inject_canonical(index_abs: str, canonical: str) -> str | None:
    """A plain exported page with just a canonical link added, or None when the
    file can't be read (the caller then serves it untouched)."""
    import html as _h

    try:
        with open(index_abs, encoding="utf-8") as f:
            html_text = f.read()
    except (OSError, UnicodeDecodeError):
        return None
    tag = f'<link rel="canonical" href="{_h.escape(canonical)}"/>'
    return html_text.replace("</head>", tag + "</head>", 1)


def _entity_exists(slug: str, item_id: int) -> bool:
    """Whether a public entity page has a row behind it — the same rows the
    sitemap lists, so a soft-deleted match counts as gone."""
    from app.extensions import db
    from app.services.sitemap import _entity_models

    model, flt = _entity_models()[slug]
    q = db.session.query(model.id).filter(model.id == item_id)
    if flt is not None:
        q = q.filter(flt)
    return q.first() is not None


def _render_share_page(
    index_abs: str, meta: dict | None, og_type: str = "website",
    schema_type: str | None = None, canonical: str | None = None,
):
    """Serve a static-export page with per-item preview tags injected from `meta`
    (title / description / optional image), or None to fall back to the plain file.
    ``schema_type`` (a schema.org type) additionally emits JSON-LD structured data.
    A preview tweak must never break page serving, so any error yields None."""
    from flask import request

    if meta is None:
        return None
    try:
        with open(index_abs, encoding="utf-8") as f:
            html_text = f.read()
        base = f"{request.scheme}://{request.host}"
        url = base + request.full_path.rstrip("?")
        # A club crest (image_is_logo) is flattened to an opaque, padded 600 square
        # so mobile WhatsApp/Telegram don't drop it; photos/covers pass through
        # as-is. A real photo gets the wide summary_large_image card; a logo or the
        # app-icon fallback stays the small square card. image_dims feeds the
        # og:image:width/height hints (known for the squares; probed for photos).
        image_dims: tuple[int, int] | None = None
        large_image = False
        if meta.get("image_is_logo"):
            image = _og_image_url(base, meta.get("image"))
            if image:
                image_dims = (600, 600)  # padded square from _card_logo / /og-image
        else:
            image = _abs_url(base, meta.get("image"))
            if image:
                large_image = True
                image_dims = _upload_image_dims(image)
        jsonld_image = None  # same as og:image
        if not image:
            image = base + "/icons/icon-512.png"
            image_dims, large_image = (512, 512), False
            jsonld_image = ""  # the app icon isn't the item's image
        return _inject_share_meta(
            html_text, meta, url, image, og_type=og_type, schema_type=schema_type,
            image_dims=image_dims, large_image=large_image,
            canonical=canonical or _canonical_entity_url(base, request.path),
            jsonld_image=jsonld_image,
        )
    except Exception:  # noqa: BLE001
        return None


def _competition_share_page(index_abs: str, item_id: int | None = None):
    """Competition preview: name + age title, tab description. When a team is
    open (…&team=<id>), preview that team instead — name + season + crest.

    ``item_id`` serves the /competition/<id> path form; falls back to ?id=."""
    from flask import request

    try:
        cid = item_id if item_id is not None else int(request.args.get("id", ""))
    except (TypeError, ValueError):
        return None
    team = request.args.get("team")
    if team:
        try:
            meta = _competition_team_share_meta(cid, int(team))
        except (TypeError, ValueError):
            meta = None
        if meta is not None:
            return _render_share_page(
                index_abs, meta, og_type="profile", schema_type="SportsTeam",
            )
        # An unknown team id falls back to the competition card below.
    meta = _competition_share_meta(cid, request.args.get("tab"), request.args.get("stat"))
    return _render_share_page(index_abs, meta, schema_type="SportsEvent")


def _news_share_meta(news_id: int) -> dict | None:
    """Title + snippet + cover image for a shared news item's preview, or None
    when it doesn't exist or isn't published."""
    from app.extensions import db
    from app.models import News

    n = db.session.get(News, news_id)
    if n is None or not n.is_published:
        return None
    title = (n.title_ar or n.title_en or "خبر").strip()
    body = " ".join((n.details_ar or n.details_en or "").split())  # collapse newlines
    if len(body) > 160:
        body = body[:159].rstrip() + "…"
    image = n.image_url or ""
    if not image and isinstance(n.images, list) and n.images:
        image = str(n.images[0] or "")
    return {"title": title, "description": body or "اضغط لقراءة الخبر", "image": image}


def _news_share_page(index_abs: str):
    """News preview: headline title, snippet, cover image."""
    from flask import request

    try:
        meta = _news_share_meta(int(request.args.get("id", "")))
    except (TypeError, ValueError):
        return None
    return _render_share_page(index_abs, meta, og_type="article", schema_type="NewsArticle")


def _tla3bny_news_share_meta(news_id: int) -> dict | None:
    """Title + snippet + cover image for a shared *tla3bny* news item, or None
    when it doesn't exist or isn't published. Mirrors _news_share_meta but reads
    the tla3bny model (title/body/image_path) instead of the youthscores one."""
    from app.extensions import db
    from app.models import Tla3bnyNews

    n = db.session.get(Tla3bnyNews, news_id)
    if n is None or not n.is_published:
        return None
    title = (n.title or "خبر").strip()
    body = " ".join((n.body or "").split())  # collapse newlines/runs of space
    if len(body) > 160:
        body = body[:159].rstrip() + "…"
    image = (n.image_path or "").strip()
    if not image and isinstance(n.images, list) and n.images:
        image = str(n.images[0] or "").strip()
    # image_path is stored bare ("uploads/…") or as an absolute URL; make it a
    # same-origin path so _abs_url can absolutize it against the request host.
    if image and not image.startswith(("http://", "https://")):
        image = "/" + image.lstrip("/")
    return {"title": title, "description": body or "اضغط لقراءة الخبر", "image": image}


def _tla3bny_share_page(index_abs: str):
    """Per-item WhatsApp/social preview for the tla3bny app (a static export).
    Keyed off a ``news=<id>`` param, so both /news/?news=<id> and the competition
    page /competition/?id=<c>&tab=news&news=<id> get the item's card. Any failure
    (or no news param) returns None, so the plain page is served unchanged."""
    from flask import request

    nid = request.args.get("news")
    if not nid or not nid.isdigit():
        return None
    meta = _tla3bny_news_share_meta(int(nid))
    return _render_share_page(index_abs, meta, og_type="article", schema_type="NewsArticle")


# ── tla3bny per-entity share previews ────────────────────────────────────────
# The same machinery as the youthscores builders below (_render_share_page +
# _inject_share_meta + the signed /og-image proxy), but reading the tla3bny
# models' name/name_en + *_path fields. A tla3bny logo/photo is stored either as
# a bare "uploads/…" path or an absolute URL.

def _t3_name(ar, en, fallback: str) -> str:
    return (str(ar or "").strip() or str(en or "").strip() or fallback)


def _t3_media(path) -> str:
    """Normalise a stored tla3bny image (bare 'uploads/…' or absolute URL) to a
    same-origin path _abs_url / _og_image_url can absolutize; '' when unset."""
    p = (path or "").strip()
    if not p:
        return ""
    return p if p.startswith(("http://", "https://")) else "/" + p.lstrip("/")


def _tla3bny_academy_share_meta(academy_id: int) -> dict | None:
    from app.extensions import db
    from app.models import Tla3bnyAcademy

    a = db.session.get(Tla3bnyAcademy, academy_id)
    if a is None:
        return None
    return {
        "title": _t3_name(a.name, a.name_en, "أكاديمية"),
        "description": (a.description or "").strip(),
        "image": _t3_media(a.logo_path),
        "image_is_logo": True,
    }


def _tla3bny_team_share_meta(team_id: int) -> dict | None:
    from app.extensions import db
    from app.models import Tla3bnyTeam

    t = db.session.get(Tla3bnyTeam, team_id)
    if t is None:
        return None
    logo = t.academy.logo_path if t.academy else None
    return {
        "title": t.display_name() or "فريق",
        "description": (t.description or "").strip(),
        "image": _t3_media(logo),
        "image_is_logo": True,
    }


def _tla3bny_coach_share_meta(coach_id: int) -> dict | None:
    from app.extensions import db
    from app.models import Tla3bnyCoach

    c = db.session.get(Tla3bnyCoach, coach_id)
    if c is None:
        return None
    return {
        "title": _t3_name(c.name, c.name_en, "مدرب"),
        "description": (c.role_ar or "مدرب").strip(),
        "image": _t3_media(c.photo_path),  # a real photo — served directly, not flattened
    }


def _tla3bny_player_share_meta(player_id: int) -> dict | None:
    from app.extensions import db
    from app.models import Tla3bnyPlayer

    p = db.session.get(Tla3bnyPlayer, player_id)
    if p is None:
        return None
    bits = [b for b in ((p.position or "").strip(), (str(p.dob.year) if p.dob else "")) if b]
    return {
        "title": _t3_name(p.name, p.name_en, "لاعب"),
        "description": " · ".join(bits),
        "image": _t3_media(p.photo_path),  # a real photo — served directly, not flattened
    }


def _tla3bny_competition_share_meta(competition_id: int) -> dict | None:
    from app.extensions import db
    from app.models import Tla3bnyCompetition

    comp = db.session.get(Tla3bnyCompetition, competition_id)
    if comp is None:
        return None
    name = _t3_name(comp.name, comp.name_en, "البطولة")
    # start_date/end_date are nullable here — a competition without dates yields no
    # event dict, so _jsonld_script omits the (would-be invalid) Event block.
    event = _event_fields(
        comp.start_date, location="مصر", end=comp.end_date,
        status="scheduled", organizer=name,
    )
    return {
        "title": name,
        "description": (comp.description or "").strip(),
        "image": _t3_media(comp.logo_path),
        "image_is_logo": True,
        "event": event,
    }


def _tla3bny_match_share_meta(match_id: int) -> dict | None:
    from app.extensions import db
    from app.models import Tla3bnyMatch

    m = db.session.get(Tla3bnyMatch, match_id)
    if m is None:
        return None
    home = m.home_team.display_name() if m.home_team else "?"
    away = m.away_team.display_name() if m.away_team else "?"
    if m.home_score is not None and m.away_score is not None:
        title = f"{home} {m.home_score} - {m.away_score} {away}"
    else:
        title = f"{home} × {away}"
    comp = _t3_name(m.competition.name, m.competition.name_en, "") if m.competition else ""
    rnd = (m.round or "").strip()
    desc = " — ".join(p for p in (comp, (f"الجولة {rnd}" if rnd else "")) if p)
    logo = m.home_team.academy.logo_path if m.home_team and m.home_team.academy else None
    from datetime import timedelta

    start = m.match_date  # combines date + optional HH:MM; None for a TBD fixture
    event = _event_fields(
        start, location=(m.venue or "").strip() or comp or "مصر",
        end=start + timedelta(hours=2) if start else None,
        status=m.status, competitors=[home, away], organizer=comp or "تلعبني",
    )
    return {
        "title": title,
        "description": desc,
        "image": _t3_media(logo),
        "image_is_logo": True,
        "event": event,
    }


def _tla3bny_entity_share_page(builder, index_abs: str, schema_type: str, item_id=None):
    """Serve a tla3bny static-export page with per-entity OG injected from
    ``builder``. ``item_id`` serves the /<entity>/<id> path form; otherwise it
    falls back to the ?id= query form (how the tla3bny app links internally)."""
    from flask import request

    try:
        eid = item_id if item_id is not None else int(request.args.get("id", ""))
        meta = builder(eid)
    except (TypeError, ValueError):
        return None
    return _render_share_page(index_abs, meta, schema_type=schema_type)


# entity page name → (meta builder, schema.org type). Drives both the ?id= query
# form (every host serving the tla3bny app) and the /<entity>/<id> path form.
_TLA3BNY_SHARE_SPECS = {
    "match": (_tla3bny_match_share_meta, "SportsEvent"),
    "player": (_tla3bny_player_share_meta, "Person"),
    "coach": (_tla3bny_coach_share_meta, "Person"),
    "team": (_tla3bny_team_share_meta, "SportsTeam"),
    "competition": (_tla3bny_competition_share_meta, "SportsEvent"),
    "academy": (_tla3bny_academy_share_meta, "SportsOrganization"),
}


def _club_share_meta(club_id: int) -> dict | None:
    """Title (club name) + logo for a shared club link — no description, just the
    name and crest. None when the club doesn't exist."""
    from app.extensions import db
    from app.models import Club

    club = db.session.get(Club, club_id)
    if club is None:
        return None
    name = (club.name_ar or club.name_en or "نادي").strip()
    bits = [name, (club.city_ar or club.city_en or "").strip()]
    if club.teams:
        bits.append(f"فرق الناشئين ({len(club.teams)})")
    return {"title": name, "image": _card_logo(club.logo_url), "image_is_logo": True,
            "search_description": " · ".join(b for b in bits if b)}


def _club_share_page(index_abs: str, item_id: int | None = None):
    """Club preview: club name title, club logo (no description).

    ``item_id`` serves the /club/<id> path form; falls back to ?id=."""
    from flask import request

    try:
        cid = item_id if item_id is not None else int(request.args.get("id", ""))
        meta = _club_share_meta(cid)
    except (TypeError, ValueError):
        return None
    return _render_share_page(index_abs, meta, schema_type="SportsOrganization")


def _venue_share_meta(venue_id: int) -> dict | None:
    """Venue preview: the ground's name and how many matches it hosted, with its
    map link in the JSON-LD. None when the venue doesn't exist."""
    import sqlalchemy as sa

    from app.extensions import db
    from app.models import Match, Venue

    v = db.session.get(Venue, venue_id)
    if v is None:
        return None
    name = (v.name_ar or v.name_en or "ملعب").strip()
    n = (db.session.query(sa.func.count(Match.id))
         .filter(Match.venue_id == v.id, Match.deleted_at.is_(None)).scalar() or 0)
    extra = {"address": name}
    if (v.url or "").strip():
        extra["hasMap"] = v.url.strip()
    return {"title": name,
            "description": f"{n} مباراة على هذا الملعب" if n else "",
            "jsonld_extra": extra}


def _venue_share_page(index_abs: str, item_id: int | None = None):
    """Venue preview. ``item_id`` serves the /venue/<id> path form; falls back to ?id=."""
    from flask import request

    try:
        vid = item_id if item_id is not None else int(request.args.get("id", ""))
        meta = _venue_share_meta(vid)
    except (TypeError, ValueError):
        return None
    return _render_share_page(index_abs, meta, schema_type="StadiumOrArena")


def _team_share_meta(team_id: int) -> dict | None:
    """Title (club name + age) + the academy/sponsor alias (description) + the
    club's logo for a shared team link. A team is a club's squad for one age
    group, so the club owns the name and crest; the alias it plays under shows
    beneath. None when the team doesn't exist."""
    from app.extensions import db
    from app.models import AgeGroup, Club, Team
    from app.api.serializers import _squad_second_name

    t = db.session.get(Team, team_id)
    if t is None:
        return None
    club = db.session.get(Club, t.club_id) if t.club_id else None
    name = ((club.name_ar or club.name_en) if club else "").strip() or "فريق"
    logo = _card_logo(club.logo_url) if club else ""
    age = ""
    if t.age_group_id:
        ag = db.session.get(AgeGroup, t.age_group_id)
        if ag:
            age = (ag.name_ar or ag.name_en or "").strip()
    title = " - ".join(p for p in (name, age) if p) or name
    # The academy/sponsor alias this squad plays under; dropped when it just
    # repeats the club name. Empty description means no card blurb (see
    # _inject_share_meta), so the old name-only card is unchanged for teams
    # without an alias.
    na, ne = _squad_second_name(t)
    alt = (na or ne or "").strip()
    alt = "" if alt == name else alt
    return {"title": title, "description": alt, "image": logo, "image_is_logo": True,
            "search_description": " · ".join(
                b for b in (title, alt, "اللاعبون والجهاز الفني والبطولات") if b)}


def _team_share_page(index_abs: str, item_id: int | None = None):
    """Team preview: club name + age title, club logo (no description).

    ``item_id`` serves the /team/<id> path form; falls back to ?id=."""
    from flask import request

    try:
        tid = item_id if item_id is not None else int(request.args.get("id", ""))
        meta = _team_share_meta(tid)
    except (TypeError, ValueError):
        return None
    return _render_share_page(index_abs, meta, schema_type="SportsTeam")


def _player_share_meta(player_id: int) -> dict | None:
    """Title (player name) + position/birth-year line + photo for a shared player
    profile, or None when the player doesn't exist."""
    from app.extensions import db
    from app.models import Player

    p = db.session.get(Player, player_id)
    if p is None:
        return None
    name = (p.full_name_ar or p.full_name_en or "لاعب").strip()
    bits = []
    pos = (p.sub_position_ar or p.sub_position_en
           or p.position_ar or p.position_en or "").strip()
    if pos:
        bits.append(pos)
    if p.birth_year:
        bits.append(f"مواليد {p.birth_year}")
    meta = {"title": name, "description": " · ".join(bits) or "ملف لاعب",
            "image": p.profile_pic_url or ""}
    club = _player_club_name(p)
    if club:
        # Ties the person to their club for search engines (name + club queries).
        meta["jsonld_extra"] = {"memberOf": {"@type": "SportsTeam", "name": club}}
    # Name + club set apart the thousands of "مواليد 2005" profiles in search.
    meta["search_description"] = " · ".join(
        b for b in (name, *bits, club, "المباريات والأهداف والإحصائيات") if b)
    return meta


def _player_club_name(p) -> str:
    """The club of the player's current registration (else the most recent one),
    or "" when unknown. Used for the JSON-LD memberOf and the search description."""
    from datetime import date

    regs = [r for r in (p.registrations or []) if r.team and r.team.club]
    if not regs:
        return ""
    regs.sort(key=lambda r: (r.end_date is None, r.start_date or date.min), reverse=True)
    club = regs[0].team.club
    return (club.name_ar or club.name_en or "").strip()


def _player_share_page(index_abs: str, item_id: int | None = None):
    """Player preview: name title, position + birth year, photo.

    ``item_id`` serves the /player/<id> path form; falls back to ?id=."""
    from flask import request

    try:
        pid = item_id if item_id is not None else int(request.args.get("id", ""))
        meta = _player_share_meta(pid)
    except (TypeError, ValueError):
        return None
    return _render_share_page(index_abs, meta, og_type="profile", schema_type="Person")


def _join_place(*parts: str) -> str:
    """Join the non-empty pieces of a place with " - " (e.g. club + age group)."""
    return " - ".join(p for p in (p.strip() for p in parts if p) if p)


def _coach_post_label(stints) -> str:
    """The coach's current post, formatted for the share card, from ``stints`` —
    each ``(is_current, start_date, role, place)``.

    Picks the actual current post (open end_date) first, else the most recent and
    marks it "(سابقًا)". Formats as "role — place" (either alone if the other is
    missing). Empty string when there's nothing to show."""
    def _post(role: str, place: str) -> str:
        role, place = role.strip(), place.strip()
        return f"{role} — {place}" if role and place else (role or place)

    posts = [(cur, start, _post(role, place)) for cur, start, role, place in stints]
    posts = [p for p in posts if p[2]]
    posts.sort(key=lambda p: (p[0], p[1]), reverse=True)
    if not posts:
        return ""
    is_current, _, post = posts[0]
    return post if is_current else f"{post} (سابقًا)"


def _coach_share_meta(coach_id: int) -> dict | None:
    """Title (coach name) + current post + photo for a shared coach/staff profile,
    or None when the coach doesn't exist.

    The post names *where*, not just the role: a team-coaching stint reads
    "role — club - age", a club youth-sector role reads "role — club". A doctor or
    administrator thus isn't mislabelled a generic "مدرّب". See _coach_post_label
    for the current-first / "(سابقًا)" selection."""
    from datetime import date

    from app.extensions import db
    from app.models import Coach

    c = db.session.get(Coach, coach_id)
    if c is None:
        return None
    name = (c.full_name_ar or c.full_name_en or "مدرّب").strip()

    # Every stint as (is_current, start_date, role, place). Team stints name the
    # club and age group; club youth-sector roles name the club.
    stints = []
    for tc in c.team_roles:
        t = tc.team
        club = (t.club.name_ar or t.club.name_en or "") if t and t.club else ""
        age = (t.age_group.name_ar or t.age_group.name_en or "") if t and t.age_group else ""
        stints.append((tc.end_date is None, tc.start_date or date.min,
                       tc.role_ar or tc.role_en or "", _join_place(club, age)))
    for cs in c.club_roles:
        club = (cs.club.name_ar or cs.club.name_en or "") if cs.club else ""
        stints.append((cs.end_date is None, cs.start_date or date.min,
                       cs.role_ar or cs.role_en or "", club))

    return {"title": name, "description": _coach_post_label(stints) or "مدرّب",
            "image": c.profile_pic_url or ""}


def _coach_share_page(index_abs: str, item_id: int | None = None):
    """Coach preview: name title, role, photo.

    ``item_id`` serves the /coach/<id> path form; falls back to ?id=."""
    from flask import request

    try:
        cid = item_id if item_id is not None else int(request.args.get("id", ""))
        meta = _coach_share_meta(cid)
    except (TypeError, ValueError):
        return None
    return _render_share_page(index_abs, meta, og_type="profile", schema_type="Person")


# Static pages (no id) that still deserve their own card instead of the one
# generic site card. Path (without slashes) → (title, description), both Arabic.
_STATIC_SHARE = {
    "competitions": ("البطولات", "كل بطولات الناشئين — المباريات والترتيب والإحصائيات"),
    "clubs": ("الأندية", "دليل الأندية والأكاديميات المشاركة"),
    "news": ("الأخبار", "آخر أخبار بطولات الناشئين"),
    "venues": ("الملاعب", "دليل ملاعب المباريات ومواقعها على الخريطة"),
    "more": ("المزيد", "المفضلة، تواصل معنا، ومعلومات عن التطبيق"),
    "more/favourites": ("المفضلة", "بطولاتك وفرقك المفضّلة في مكان واحد"),
    "contact": ("تواصل معنا", "طرق التواصل مع Youth Scores"),
    "about": ("من نحن", "عن Youth Scores — منصّة متابعة بطولات كرة القدم للناشئين"),
    "privacy-policy": ("سياسة الخصوصية", "سياسة الخصوصية في Youth Scores"),
    "terms": ("الشروط والأحكام", "شروط استخدام Youth Scores"),
}


# SHA-256 signing-cert fingerprints for Android App Links (assetlinks.json). Two
# certs verify the app: Google Play App Signing (Play Store installs) and the
# upload key (a directly-installed release APK). Override via the
# ANDROID_CERT_FINGERPRINTS env (comma-separated) if the keys ever rotate.
_ANDROID_CERT_FINGERPRINTS = [
    "48:7F:05:34:6B:81:53:3D:54:81:39:3F:C2:B8:65:10:F1:84:3F:15:56:5A:94:D3:66:B4:F3:8B:28:44:20:CE",
    "84:79:31:AF:0D:8E:98:C8:9B:22:FD:E6:1E:7A:5E:7F:E4:F2:B5:F7:10:19:ED:9E:CF:C4:F8:10:9E:54:5D:EC",
]


def _db_timeout(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, str(default))))
    except ValueError:
        return default


def _apply_db_timeouts(app: Flask) -> None:
    """Give the MySQL driver connect/read/write timeouts.

    PyMySQL waits forever by default. A connection that dies silently mid-query
    (a network blip between the app and the DB) then blocks its request thread
    for good; enough of those and every gunicorn thread is stuck, which is the
    most likely cause of the Dec 2026 outage. With timeouts the query fails
    with an error instead, and the pool replaces the connection.

    Applied here, not in Config, because the final DB URL is only known now
    (tests swap it), and these arguments are MySQL-only. DB_READ_TIMEOUT=0 /
    DB_WRITE_TIMEOUT=0 turn a limit off (the Dockerfile does that for the
    migration step, where a big ALTER TABLE may legitimately run long)."""
    uri = str(app.config.get("SQLALCHEMY_DATABASE_URI") or "")
    if not uri.startswith("mysql"):
        return
    # Copy: from_object shares the Config class's dict with every app.
    options = dict(app.config.get("SQLALCHEMY_ENGINE_OPTIONS") or {})
    connect_args = dict(options.get("connect_args") or {})
    for arg, env, default in (
        ("connect_timeout", "DB_CONNECT_TIMEOUT", 10),
        ("read_timeout", "DB_READ_TIMEOUT", 60),
        ("write_timeout", "DB_WRITE_TIMEOUT", 60),
    ):
        seconds = _db_timeout(env, default)
        if seconds > 0:
            connect_args.setdefault(arg, seconds)
    options["connect_args"] = connect_args
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = options


def create_app(config_name: str | None = None) -> Flask:
    app = Flask(__name__)

    config_name = config_name or os.environ.get("FLASK_ENV", "development")
    app.config.from_object(CONFIGS.get(config_name, CONFIGS["development"]))

    _dsn = app.config.get("SENTRY_DSN")
    if _dsn:
        sentry_sdk.init(
            dsn=_dsn,
            integrations=[FlaskIntegration()],
            traces_sample_rate=0.05,  # 5 % of requests sampled for performance
            send_default_pii=False,
        )

    if not app.config.get("DEBUG"):
        if app.config.get("SECRET_KEY") == "dev-only-change-me":
            raise RuntimeError(
                "SECRET_KEY is not set. Set the SECRET_KEY environment variable "
                "to a secure random value before starting in production."
            )
        _api_key = app.config.get("ADMIN_API_KEY")
        if not _api_key or _api_key == "dev-admin-key":
            raise RuntimeError(
                "ADMIN_API_KEY is not set or is still the development default. "
                "Set the ADMIN_API_KEY environment variable to a secure random value."
            )
        # In production the CORS wildcard is disabled (see _cors below): with no
        # ALLOWED_ORIGINS, same-origin requests (the site + API share an origin on
        # Railway) still work, and cross-origin ones get no ACAO header. Only warn
        # so a genuinely cross-origin setup knows it must list its origins.
        if not (app.config.get("ALLOWED_ORIGINS") or "").strip():
            app.logger.warning(
                "ALLOWED_ORIGINS is not set — cross-origin browser clients will be "
                "blocked (same-origin is unaffected). Set it to a comma-separated "
                "list of exact origins if you serve the API cross-origin."
            )
        # Never run production against the throwaway local SQLite fallback.
        if str(app.config.get("SQLALCHEMY_DATABASE_URI", "")).startswith("sqlite"):
            raise RuntimeError(
                "DATABASE_URL is not set — refusing to start production against the "
                "local SQLite fallback. Point DATABASE_URL at the real database."
            )
        # Rate limits stored in per-worker memory don't hold across gunicorn
        # workers or restarts. Warn (don't fail) so limits can be made global.
        if os.environ.get("RATELIMIT_STORAGE_URI", "memory://").startswith("memory"):
            app.logger.warning(
                "RATELIMIT_STORAGE_URI is unset — rate limits are per-worker and "
                "reset on restart. Set it to redis://… so limits are shared."
            )

    # Behind a reverse proxy (Railway), trust X-Forwarded-Proto/Host so
    # request.host_url reflects the real https://<domain> — the config feed
    # embeds absolute data URLs built from it, and an http URL would be blocked
    # as mixed content on the https site.
    #
    # x_for=1 trusts exactly ONE proxy hop for X-Forwarded-For, so the rate
    # limiter and audit log key on the real client IP (not the shared proxy IP)
    # while a client still can't forge it by prepending fake entries. The app
    # MUST always sit behind exactly one trusted proxy (Railway) — never expose
    # it directly, or clients could spoof X-Forwarded-For.
    from werkzeug.middleware.proxy_fix import ProxyFix

    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    # Make INFO logs (e.g. notification dry-run lines) visible in development;
    # `flask run` otherwise leaves the app logger at WARNING.
    if app.config.get("DEBUG"):
        logging.basicConfig(level=logging.INFO)
        app.logger.setLevel(logging.INFO)

    # Emit Arabic as UTF-8, not \uXXXX escapes.
    app.json.ensure_ascii = False

    # Where uploaded images live (defaults under the instance folder).
    if not app.config.get("UPLOAD_FOLDER"):
        app.config["UPLOAD_FOLDER"] = os.path.join(app.instance_path, "uploads")
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    _apply_db_timeouts(app)
    db.init_app(app)
    migrate.init_app(app, db)
    limiter.init_app(app)
    compress.init_app(app)

    from flask import jsonify as _jsonify
    from werkzeug.exceptions import TooManyRequests

    @app.errorhandler(429)
    def _rate_limit_handler(e):
        return _jsonify({"error": "Too many requests — please slow down."}), 429

    # Registers every mapper before Alembic autogenerate inspects the metadata.
    from app import models  # noqa: F401

    from app.api import api_bp
    from app.api.admin import admin_bp
    from app.api.auth import auth_bp
    from app.api.entry import entry_bp
    from app.api.knockout import knockout_bp
    from app.api.manage import manage_bp
    from app.api.tla3bny import tla3bny_bp

    app.register_blueprint(api_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(entry_bp)
    app.register_blueprint(knockout_bp)
    app.register_blueprint(manage_bp)
    app.register_blueprint(tla3bny_bp)

    from app.commands import register_commands

    register_commands(app)

    # CORS for the browser clients (public site + admin panel on other ports).
    # In production set ALLOWED_ORIGINS to a comma-separated list of exact
    # origins (e.g. "https://youthscores.org,https://admin.youthscores.org").
    # In development the wildcard is used as a fallback so the Next.js dev
    # server (port 3000) can reach the Flask API (port 5000) without config.
    _raw_origins = app.config.get("ALLOWED_ORIGINS") or ""
    _origin_set = {o.strip() for o in _raw_origins.split(",") if o.strip()}

    @app.before_request
    def _preflight():
        if request.method == "OPTIONS":
            return ("", 204)

    @app.after_request
    def _cors(response):
        origin = request.headers.get("Origin", "")
        if _origin_set:
            if origin in _origin_set:
                response.headers["Access-Control-Allow-Origin"] = origin
                # Append, don't overwrite: Flask-Compress sets Vary: Accept-Encoding,
                # and clobbering it would break cache correctness for compressed bodies.
                response.vary.add("Origin")
        elif app.config.get("DEBUG"):
            # Development-only fallback (production requires ALLOWED_ORIGINS).
            response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-Admin-Key"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        return response

    # Browser hardening on every response. No page of ours is meant to sit in a
    # frame, so refusing framing stops a hostile site from overlaying the admin
    # panel and tricking a signed-in admin into clicks. nosniff keeps an upload
    # from being run as something other than its declared type. HSTS only on
    # https (Railway terminates TLS; ProxyFix sets the scheme), so local http
    # development isn't pinned.
    @app.after_request
    def _security_headers(response):
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "SAMEORIGIN")
        h.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
        h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.is_secure:
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    # Audit log: record every admin write operation (non-GET to /api/admin|manage|entry).
    @app.after_request
    def _audit_admin_mutations(response):
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            path = request.path
            if path.startswith(("/api/admin/", "/api/manage/", "/api/entry/")):
                try:
                    from app.services import auth as _auth
                    u = _auth.current_admin()
                    actor = u.username if u else "master_key"
                except Exception:
                    actor = "unknown"
                app.logger.info(
                    "ADMIN_MUTATION %s %s → %d  actor=%s",
                    request.method, path, response.status_code, actor,
                )
        return response

    @app.get("/uploads/<path:filename>")
    def uploaded_file(filename):
        # Private registration documents live under uploads/private/ and must only
        # be reached through the signed /api/tla3bny/player-files/<id> route (which
        # checks a short-lived token) — never this public, permanently-cached path.
        # Normalize BEFORE checking: a raw startswith() is bypassable with "."/".."
        # segments (e.g. /uploads/x/../private/<uuid> or /uploads/./private/…) that
        # collapse back into private/ once send_from_directory resolves them.
        norm = posixpath.normpath(filename.replace("\\", "/"))
        segments = norm.split("/")
        if norm.startswith(("/", "..")) or ".." in segments or "private" in segments:
            abort(404)
        # Uploads are stored under a random uuid name and never rewritten, so the
        # bytes for a given URL never change — cache them hard to keep repeat
        # image loads off Railway. (When S3/R2 is configured, files are served
        # straight from the bucket/CDN and never reach this route at all.)
        resp = send_from_directory(app.config["UPLOAD_FOLDER"], filename)
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/health/ready")
    def health_ready():
        """Readiness probe — verifies the DB is actually reachable, unlike the cheap
        liveness /health. Point the platform healthcheck here so a DB-down or
        half-migrated deploy is reported unhealthy instead of taking traffic and
        500ing every request."""
        from sqlalchemy import text
        try:
            db.session.execute(text("SELECT 1"))
            return {"status": "ready"}
        except Exception:
            app.logger.exception("readiness check failed")
            return {"status": "db_error"}, 503

    @app.get("/.well-known/assetlinks.json")
    def assetlinks():
        # Android App Links verification: lets a shared youthscores.org content
        # link (competition/news/club/team) open the native app directly. Served
        # only on the main host — the tla3bny subdomain has no linked app.
        if _is_tla3bny_host():
            abort(404)
        env = os.environ.get("ANDROID_CERT_FINGERPRINTS")
        fingerprints = (
            [f.strip() for f in env.split(",") if f.strip()]
            if env
            else _ANDROID_CERT_FINGERPRINTS
        )
        return jsonify(
            [
                {
                    "relation": ["delegate_permission/common.handle_all_urls"],
                    "target": {
                        "namespace": "android_app",
                        "package_name": "com.waellotfy.youthscores",
                        "sha256_cert_fingerprints": fingerprints,
                    },
                }
            ]
        )

    @app.get("/og-image")
    @limiter.limit("60 per minute")
    def og_image():
        """Flatten any club crest into an opaque, padded JPEG for social-share
        cards. Crests come from mixed sources (Cloudinary, 365scores, filgoal,
        Railway uploads) and are often small transparent PNGs, which WhatsApp/
        Telegram/Messenger drop or render as a blank box on mobile — while photos,
        news covers and the app icon (opaque + large) preview fine. Flatten onto
        white, pad to a 600 square, re-encode as JPEG. Cached hard so a crawler
        fetches it once.

        The ``s`` signature means it only ever fetches a URL WE emitted in an OG
        tag — not an arbitrary attacker one — so it is not an open proxy / SSRF."""
        import hmac
        import io
        from urllib.parse import urljoin

        import requests
        from PIL import Image
        from werkzeug.exceptions import HTTPException

        from app.services import storage

        def _no_image(code=404):
            """A rejected or broken source: return a short-cached empty response so
            a crawler backs off instead of re-hitting a bare, uncacheable abort —
            while still allowing a retry later if the source recovers."""
            resp = app.response_class(b"", status=code)
            resp.headers["Cache-Control"] = "public, max-age=600"
            return resp

        src = (request.args.get("u") or "").strip()
        if not hmac.compare_digest(request.args.get("s", ""), _og_sig(src)):
            return _no_image()
        if not src.startswith(("http://", "https://")) or storage._is_internal_url(src):
            return _no_image()
        _UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
        try:
            # Follow redirects ourselves, re-checking each hop against the SSRF
            # guard — requests' own following would jump to an internal Location
            # unchecked (and re-resolve DNS), so redirects are disabled here.
            resp = None
            for _ in range(4):
                resp = requests.get(src, timeout=6, stream=True,
                                    allow_redirects=False, headers={"User-Agent": _UA})
                if not resp.is_redirect:
                    break
                nxt = urljoin(src, resp.headers.get("Location", ""))
                resp.close()
                if (not nxt.startswith(("http://", "https://"))
                        or storage._is_internal_url(nxt)):
                    abort(404)
                src = nxt
            else:
                abort(404)  # too many redirects
            resp.raise_for_status()
            # Cap the download so a huge/hostile source can't exhaust memory.
            chunks, total = [], 0
            for chunk in resp.iter_content(64 * 1024):
                chunks.append(chunk)
                total += len(chunk)
                if total > 8_000_000:
                    abort(413)
            img = Image.open(io.BytesIO(b"".join(chunks)))
            if img.width * img.height > 40_000_000:  # decompression-bomb guard
                abort(413)
            img.load()
            # Flatten transparency onto white; everything becomes opaque RGB.
            if img.mode in ("RGBA", "LA", "P"):
                rgba = img.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.split()[-1])
                img = flat
            else:
                img = img.convert("RGB")
            # Scale the crest to (nearly) fill a 600 square — UP-scaling a small
            # logo so it isn't a tiny mark in a sea of white — keeping aspect, then
            # centre it with a small margin.
            size, box = 600, 560
            w, h = img.size
            scale = box / max(w, h)
            img = img.resize(
                (max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
            canvas = Image.new("RGB", (size, size), (255, 255, 255))
            canvas.paste(img, ((size - img.width) // 2, (size - img.height) // 2))
            buf = io.BytesIO()
            canvas.save(buf, "JPEG", quality=85, optimize=True)
            out = app.response_class(buf.getvalue(), mimetype="image/jpeg")
            out.headers["Cache-Control"] = "public, max-age=604800, immutable"
            return out
        except HTTPException as e:
            # Our own aborts inside the try (413 too-large / bomb, 404 bad
            # redirect): keep the status but make the reject cacheable.
            return _no_image(e.code or 404)
        except Exception:  # noqa: BLE001 - a blocked/broken source just yields no image
            return _no_image()

    # ── serve the exported Next.js sites on the same origin(s) as the API ─────
    # Two static exports share one backend, chosen by the request's Host:
    #   • the main youthscores web  → FRONTEND_DIR         (../web/out)
    #   • the tla3bny subdomain app → TLA3BNY_FRONTEND_DIR (../web-tla3bny/out)
    # The tla3bny app's routes are at ITS root (/, /standings, ...), so on
    # tla3bny.youthscores.org it is served straight from its own out/ — no path
    # prefix. The API (/api/…) and /uploads/… are shared by both hosts.
    repo_root = os.path.dirname(os.path.dirname(app.root_path))
    app.config["FRONTEND_DIR"] = os.environ.get("FRONTEND_DIR") or os.path.join(
        repo_root, "web", "out"
    )
    app.config["TLA3BNY_FRONTEND_DIR"] = os.environ.get(
        "TLA3BNY_FRONTEND_DIR"
    ) or os.path.join(repo_root, "web-tla3bny", "out")
    # Hosts that should serve the tla3bny app. Any host starting with "tla3bny."
    # matches automatically (covers the real subdomain and Railway previews);
    # add exact hosts via TLA3BNY_HOSTS (comma-separated) for anything else.
    app.config["TLA3BNY_HOSTS"] = {
        h.strip().lower()
        for h in (os.environ.get("TLA3BNY_HOSTS") or "").split(",")
        if h.strip()
    }

    def _is_tla3bny_host() -> bool:
        host = (request.host or "").split(":")[0].lower()
        return host.startswith("tla3bny.") or host in app.config["TLA3BNY_HOSTS"]

    def _frontend_root() -> str:
        return (
            app.config["TLA3BNY_FRONTEND_DIR"]
            if _is_tla3bny_host()
            else app.config["FRONTEND_DIR"]
        )

    def _serve_frontend(path: str):
        """Serve the static export (for the current Host) for a browser path.

        The export uses trailingSlash, so /standings/ is the file
        standings/index.html. Real files (JS, CSS, manifest, icons) are served
        as-is; an unmatched path returns the exported 404 page.
        """
        root = _frontend_root()
        if not os.path.isdir(root):
            abort(404)
        if path and os.path.isfile(os.path.join(root, path)):
            resp = send_from_directory(root, path)
            # Next.js content-hashes everything under _next/static, so the URL
            # changes whenever the file does — safe to cache forever. Other
            # assets (icons, manifest) get a modest cache. This keeps repeat
            # asset loads off Railway's compute and egress.
            if path.startswith("_next/static/"):
                resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            elif path.endswith((".txt", ".html")):
                # The App Router RSC "flight" payloads (…/index.txt) and the HTML
                # shells are build-specific, but their URLs are NOT content-hashed
                # like _next/static. Caching them lets a browser (or an edge/CDN)
                # keep a stale payload after a deploy; it references old chunk
                # hashes that 404 on the new build, so the router falls back to a
                # hard navigation and the user lands on the raw index.txt. Force a
                # revalidation on every load (cheap via ETag → 304) so the current
                # build is always used. Mirrors the HTML-shell rule below.
                resp.headers["Cache-Control"] = "public, max-age=0, must-revalidate"
            else:
                resp.headers.setdefault("Cache-Control", "public, max-age=3600")
            return resp
        # Path-route entity pages (youthscores host only; tla3bny app lives at its
        # own root). Static export can't prebuild every id, so /<entity>/<id> is
        # served from the entity's sentinel shell (<entity>/_/index.html) with fresh
        # per-item OG injected here; the legacy /<entity>?id=<id> permanently
        # redirects. Add an entity by mapping it to its share builder (which must
        # accept an explicit item_id) and shipping the matching web [id] route.
        _path_route_builders = {
            "match": _match_share_page,
            "club": _club_share_page,
            "competition": _competition_share_page,
            "team": _team_share_page,
            "player": _player_share_page,
            "coach": _coach_share_page,
            "venue": _venue_share_page,
        }
        if not _is_tla3bny_host():
            head = path.split("/", 1)[0]
            builder = _path_route_builders.get(head)
            if builder is not None:
                if path.rstrip("/") == head and request.args.get("id", "").isdecimal():
                    # Preserve any other query params (e.g. competition's tab/team)
                    # on the redirect to the canonical path form.
                    from urllib.parse import urlencode

                    rest = urlencode(
                        [(k, v) for k, v in request.args.items(multi=True) if k != "id"]
                    )
                    target = f"/{head}/{request.args['id']}/"
                    if rest:
                        target += f"?{rest}"
                    return redirect(target, code=301)
                # ASCII digits, and few enough to fit the id column.
                mm = re.fullmatch(rf"{head}/([0-9]{{1,18}})", path.rstrip("/"))
                if mm:
                    shell = os.path.join(root, head, "_", "index.html")
                    if os.path.isfile(shell):
                        shared = builder(shell, item_id=int(mm.group(1)))
                        if shared is None:
                            with open(shell, encoding="utf-8") as fh:
                                shared = fh.read()
                        resp = app.response_class(shared, mimetype="text/html")
                        resp.headers["Cache-Control"] = "public, max-age=0, must-revalidate"
                        # Same shell (it shows "not found" itself), but a real 404
                        # so search engines don't index it as a duplicate page.
                        # Asked of the DB, not inferred from a failed preview.
                        if not _entity_exists(head, int(mm.group(1))):
                            resp.status_code = 404
                        return resp
        index = os.path.join(path, "index.html") if path else "index.html"
        if os.path.isfile(os.path.join(root, index)):
            # A shared /competition, /news or /club link (…?id=…) gets per-item
            # Open Graph tags injected so its WhatsApp/social preview names the
            # item, instead of the one generic card every static page ships with.
            # Only on the youthscores host, only when an id is present; any failure
            # falls through to the plain file below.
            _share_builders = {
                "competition": _competition_share_page,
                "match": _match_share_page,
                "news": _news_share_page,
                "club": _club_share_page,
                "team": _team_share_page,
                "player": _player_share_page,
                "coach": _coach_share_page,
                "venue": _venue_share_page,
            }
            page = path.strip("/")
            shared = None
            if not _is_tla3bny_host():
                canonical = _canonical_static_url(
                    f"{request.scheme}://{request.host}", request.path)
                builder = _share_builders.get(page)
                if builder is not None and request.args.get("id"):
                    # A per-item page (…?id=…): name the item in the card.
                    shared = builder(os.path.join(root, index))
                elif page in _STATIC_SHARE:
                    # A static section (venues, more, about…): its own fixed card.
                    title, desc = _STATIC_SHARE[page]
                    shared = _render_share_page(
                        os.path.join(root, index),
                        {"title": title, "description": desc},
                        canonical=canonical,
                    )
                elif canonical:
                    # The home page: its own title/description, plus a canonical.
                    shared = _inject_canonical(os.path.join(root, index), canonical)
            else:
                # The tla3bny app: a shared …?news=<id> link previews that news
                # item; a shared entity page (…/?id=<id>) previews that entity
                # (match / player / coach / team / competition / academy) so its
                # WhatsApp/social card names the item instead of the generic app.
                shared = _tla3bny_share_page(os.path.join(root, index))
                if shared is None:
                    spec = _TLA3BNY_SHARE_SPECS.get(page)
                    if spec is not None and request.args.get("id"):
                        shared = _tla3bny_entity_share_page(
                            spec[0], os.path.join(root, index), spec[1]
                        )
            if shared is not None:
                resp = app.response_class(shared, mimetype="text/html")
                resp.headers["Cache-Control"] = "public, max-age=0, must-revalidate"
                return resp
            # HTML shells must revalidate so a deploy's new asset hashes are
            # picked up promptly rather than served from a stale cache.
            resp = send_from_directory(root, index)
            resp.headers["Cache-Control"] = "public, max-age=0, must-revalidate"
            return resp
        if os.path.isfile(os.path.join(root, "404.html")):
            return send_from_directory(root, "404.html"), 404
        abort(404)

    # ── Dynamic sitemaps (youthscores host only) ────────────────────────────────
    # Generated from the DB at request time — the static export can't enumerate
    # entity ids. These specific rules win over the /<path:path> catch-all, so they
    # shadow any stale out/sitemap*.xml. tla3bny gets the plain static file (if any).
    def _sitemap_base() -> str:
        return request.url_root.rstrip("/")

    def _xml(body: str):
        resp = app.response_class(body, mimetype="application/xml")
        resp.headers["Cache-Control"] = "public, max-age=3600"
        return resp

    @app.get("/sitemap.xml")
    def _sitemap_index():
        if _is_tla3bny_host():
            return _serve_frontend("sitemap.xml")
        from app.services import sitemap
        return _xml(sitemap.index_xml(_sitemap_base()))

    @app.get("/sitemap-pages.xml")
    def _sitemap_pages():
        if _is_tla3bny_host():
            abort(404)
        from app.services import sitemap
        return _xml(sitemap.pages_xml(_sitemap_base()))

    @app.get("/sitemap-<slug>-<int:page>.xml")
    def _sitemap_entity(slug, page):
        if _is_tla3bny_host():
            abort(404)
        from app.services import sitemap
        body = sitemap.entity_xml(slug, page, _sitemap_base())
        if body is None:
            abort(404)
        return _xml(body)

    @app.get("/")
    def _frontend_index():
        return _serve_frontend("")

    @app.get("/<path:path>")
    def _frontend_path(path):
        # The API and uploads have their own, more specific routes; guard here so
        # an unknown /api/... path returns a 404 rather than the HTML shell.
        if path.startswith(("api/", "uploads/")):
            abort(404)
        return _serve_frontend(path)

    # Last, so the hung-request tracker is the outermost WSGI layer and sees every
    # request from the start, before ProxyFix and any before_request hook.
    from .watchdog import init_app as _init_watchdog
    _init_watchdog(app)

    return app
