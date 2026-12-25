"""Admin write endpoints, guarded by bearer-token role checks.

- Managing admin users requires the superadmin role.
- Content (news, venues) requires editor or above; creating news/venue also
  broadcasts a notification.

The ADMIN_API_KEY still works as a master key (see services/auth) for scripts.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime, timedelta, timezone

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError
from flask import Blueprint, Response, current_app, jsonify, request

from app.extensions import db, limiter
from app.models import (Ad, AdDailyStat, AdEvent, AdminUser, AdSettings, AppVersion, Competition,
                        DeviceFollow, Match, News, Team, Venue)
from app.models import codes
from app.services import ad_rollup, auth, images, notifications, upload_gc, venue_contact, venue_names
from app.services.db_errors import admin_db_error
from app.services.local_time import local_tz, today_local
from app.api.serializers import ad_settings_dto

admin_bp = Blueprint("admin", __name__)
admin_bp.register_error_handler(SQLAlchemyError, admin_db_error)


def _base_url() -> str:
    return (current_app.config.get("API_BASE_URL") or request.host_url).rstrip("/")


# ── admin user management (superadmin) ───────────────────────────────────────

@admin_bp.get("/api/admin/users")
@auth.role_required("superadmin")
def list_users():
    users = AdminUser.query.order_by(AdminUser.id).all()
    return jsonify({"users": [auth.public_user(u) for u in users]})


@admin_bp.post("/api/admin/users")
@limiter.limit("20 per hour")
@auth.role_required("superadmin")
def create_user():
    j = request.get_json(silent=True) or {}
    username = (j.get("username") or "").strip()
    password = j.get("password") or ""
    role = (j.get("role") or "clerk").strip()
    full_name = (j.get("full_name") or "").strip() or None

    if not 3 <= len(username) <= 60:
        return jsonify({"error": "اسم المستخدم يجب أن يكون بين 3 و60 حرفًا"}), 400
    if not 8 <= len(password) <= 128:
        return jsonify({"error": "كلمة المرور يجب أن تكون بين 8 و128 حرفًا"}), 400
    if role not in codes.ADMIN_ROLE:
        return jsonify({"error": f"صلاحية غير معروفة: {role}"}), 400
    if AdminUser.query.filter_by(username=username).first():
        return jsonify({"error": "اسم المستخدم مستخدم بالفعل"}), 409

    user = AdminUser(username=username, full_name=full_name, role=role)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return jsonify({"user": auth.public_user(user)}), 201


@admin_bp.patch("/api/admin/users/<int:user_id>")
@limiter.limit("30 per hour")
@auth.role_required("superadmin")
def update_user(user_id: int):
    user = db.session.get(AdminUser, user_id)
    if user is None:
        return jsonify({"error": "المستخدم غير موجود"}), 404

    j = request.get_json(silent=True) or {}
    me = auth.current_admin()

    if "full_name" in j:
        user.full_name = (j.get("full_name") or "").strip() or None
    if "username" in j:
        username = (j.get("username") or "").strip()
        if not 3 <= len(username) <= 60:
            return jsonify({"error": "اسم المستخدم يجب أن يكون بين 3 و60 حرفًا"}), 400
        clash = AdminUser.query.filter_by(username=username).first()
        if clash and clash.id != user.id:
            return jsonify({"error": "اسم المستخدم مستخدم بالفعل"}), 409
        user.username = username
    if "role" in j:
        role = (j.get("role") or "").strip()
        if role not in codes.ADMIN_ROLE:
            return jsonify({"error": f"صلاحية غير معروفة: {role}"}), 400
        # Don't let a superadmin strip their own powers and lock everyone out.
        if me and me.id == user.id and role != "superadmin":
            return jsonify({"error": "لا يمكنك تغيير صلاحية حسابك"}), 400
        user.role = role
    if "is_active" in j:
        active = bool(j.get("is_active"))
        if me and me.id == user.id and not active:
            return jsonify({"error": "لا يمكنك تعطيل حسابك"}), 400
        user.is_active = active
    if j.get("password"):
        if not 8 <= len(j["password"]) <= 128:
            return jsonify({"error": "كلمة المرور يجب أن تكون بين 8 و128 حرفًا"}), 400
        user.set_password(j["password"])

    db.session.commit()
    return jsonify({"user": auth.public_user(user)})


@admin_bp.delete("/api/admin/users/<int:user_id>")
@limiter.limit("30 per hour")
@auth.role_required("superadmin")
def delete_user(user_id: int):
    user = db.session.get(AdminUser, user_id)
    if user is None:
        return jsonify({"error": "المستخدم غير موجود"}), 404

    me = auth.current_admin()
    if me and me.id == user.id:
        return jsonify({"error": "لا يمكنك حذف حسابك"}), 400
    # Never remove the last superadmin who can still sign in, or the panel
    # locks everyone out.
    if user.role == "superadmin":
        other_active = AdminUser.query.filter(
            AdminUser.role == "superadmin",
            AdminUser.is_active.is_(True),
            AdminUser.id != user.id,
        ).count()
        if other_active == 0:
            return jsonify({"error": "لا يمكن حذف آخر مدير عام نشِط"}), 400

    db.session.delete(user)
    db.session.commit()
    return jsonify({"deleted": user_id})


# ── content (editor+) ────────────────────────────────────────────────────────

def _parse_date(value, default_today=True):
    if value:
        try:
            return date.fromisoformat(str(value))
        except ValueError:
            pass
    return today_local() if default_today else None


def _clean_images(raw) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [u.strip() for u in raw if isinstance(u, str) and u.strip()]


def _news_dto(n: News) -> dict:
    return {
        "id": n.id, "date": n.date.isoformat(),
        "title_ar": n.title_ar, "title_en": n.title_en,
        "details_ar": n.details_ar, "details_en": n.details_en,
        "image_url": n.image_url, "images": n.images or [],
        "is_published": n.is_published,
    }


@admin_bp.post("/api/admin/upload")
@limiter.limit("120 per hour")
@auth.role_required("editor")
def upload_image():
    fs = request.files.get("file")
    if fs is None or not fs.filename:
        return jsonify({"error": "لم يتم اختيار ملف"}), 400
    try:
        name = images.process_upload(fs)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    # process_upload returns a full URL when S3/R2 is configured, else a bare
    # local filename served by the /uploads/ route.
    url = name if name.startswith("http") else f"{_base_url()}/uploads/{name}"
    return jsonify({"url": url})


@admin_bp.get("/api/admin/news")
@auth.role_required("editor")
def list_news():
    items = News.query.order_by(News.date.desc(), News.id.desc()).all()
    return jsonify({"news": [_news_dto(n) for n in items]})


def _notify_news_once(n: News) -> dict:
    """Tell followers about a published item the first time it is published,
    whether that is on creation or when a draft is published later."""
    if not n.is_published:
        return {"status": "skipped_draft"}
    if n.notified_at is not None:
        return {"status": "already_sent"}
    n.notified_at = datetime.utcnow()
    db.session.commit()
    return notifications.notify_new_news(n)


@admin_bp.post("/api/admin/news")
@auth.role_required("editor")
def create_news():
    j = request.get_json(silent=True) or {}
    gallery = _clean_images(j.get("images"))
    news = News(
        date=_parse_date(j.get("date")),
        title_ar=(j.get("title_ar") or None),
        title_en=(j.get("title_en") or None),
        details_ar=(j.get("details_ar") or None),
        details_en=(j.get("details_en") or None),
        # image_url is the thumbnail; default it to the first gallery image.
        image_url=(j.get("image_url") or (gallery[0] if gallery else None)),
        images=(gallery or None),
        is_published=bool(j.get("is_published", True)),
    )
    if not (news.title_ar or news.title_en):
        return jsonify({"error": "العنوان مطلوب"}), 400

    db.session.add(news)
    db.session.commit()
    result = _notify_news_once(news)
    return jsonify({"id": news.id, "notification": result, "news": _news_dto(news)}), 201


@admin_bp.patch("/api/admin/news/<int:nid>")
@auth.role_required("editor")
def update_news(nid: int):
    n = db.session.get(News, nid)
    if n is None:
        return jsonify({"error": "الخبر غير موجود"}), 404
    j = request.get_json(silent=True) or {}
    old_images = [n.image_url, *(n.images or [])]
    for k in ("title_ar", "title_en", "details_ar", "details_en"):
        if k in j:
            setattr(n, k, (j.get(k) or None))
    if "images" in j:
        gallery = _clean_images(j.get("images"))
        n.images = gallery or None
        n.image_url = j.get("image_url") or (gallery[0] if gallery else None)
    if "date" in j:
        n.date = _parse_date(j.get("date"))
    if "is_published" in j:
        n.is_published = bool(j.get("is_published"))
    db.session.commit()
    upload_gc.delete_dropped(old_images, [n.image_url, *(n.images or [])])
    result = _notify_news_once(n)
    return jsonify({"news": _news_dto(n), "notification": result})


@admin_bp.delete("/api/admin/news/<int:nid>")
@auth.role_required("editor")
def delete_news(nid: int):
    n = db.session.get(News, nid)
    if n is None:
        return jsonify({"error": "الخبر غير موجود"}), 404
    old_images = [n.image_url, *(n.images or [])]
    db.session.delete(n)
    db.session.commit()
    upload_gc.delete_dropped(old_images, [])
    return jsonify({"deleted": nid})


_BAD_WHATSAPP = "رقم الواتساب غير صحيح"


@admin_bp.post("/api/admin/venues")
@auth.role_required("editor")
def create_venue():
    j = request.get_json(silent=True) or {}
    if not (j.get("name_ar") or j.get("name_en")):
        return jsonify({"error": "اسم الملعب مطلوب"}), 400

    try:
        manager_whatsapp = venue_contact.normalize_whatsapp(j.get("manager_whatsapp"))
    except venue_contact.InvalidNumber:
        return jsonify({"error": _BAD_WHATSAPP}), 400
    venue = Venue(
        name_ar=(j.get("name_ar") or None),
        name_en=(j.get("name_en") or None),
        url=(j.get("url") or None),
        manager_name=((j.get("manager_name") or "").strip()[:120] or None),
        manager_whatsapp=manager_whatsapp,
    )
    db.session.add(venue)
    db.session.commit()
    result = notifications.notify_new_venue(venue)
    return jsonify({"id": venue.id, "notification": result}), 201


def _venue_dto(v: Venue) -> dict:
    return {"id": v.id, "name_ar": v.name_ar, "name_en": v.name_en, "url": v.url,
            "manager_name": v.manager_name, "manager_whatsapp": v.manager_whatsapp}


@admin_bp.get("/api/admin/venues")
@auth.role_required("editor")
def list_venues():
    items = Venue.query.order_by(Venue.name_ar, Venue.name_en, Venue.id).all()
    return jsonify({"venues": [_venue_dto(v) for v in items]})


@admin_bp.patch("/api/admin/venues/<int:vid>")
@auth.role_required("editor")
def update_venue(vid: int):
    v = db.session.get(Venue, vid)
    if v is None:
        return jsonify({"error": "الملعب غير موجود"}), 404
    j = request.get_json(silent=True) or {}
    if "name_ar" in j:
        v.name_ar = (j.get("name_ar") or None)
    if "name_en" in j:
        v.name_en = (j.get("name_en") or None)
    if "url" in j:
        v.url = (j.get("url") or None)
    if "manager_name" in j:
        v.manager_name = ((j.get("manager_name") or "").strip()[:120] or None)
    if "manager_whatsapp" in j:
        try:
            v.manager_whatsapp = venue_contact.normalize_whatsapp(j.get("manager_whatsapp"))
        except venue_contact.InvalidNumber:
            return jsonify({"error": _BAD_WHATSAPP}), 400
    if not (v.name_ar or v.name_en):
        return jsonify({"error": "اسم الملعب مطلوب"}), 400
    db.session.commit()
    return jsonify({"venue": _venue_dto(v)})


@admin_bp.delete("/api/admin/venues/<int:vid>")
@auth.role_required("editor")
def delete_venue(vid: int):
    v = db.session.get(Venue, vid)
    if v is None:
        return jsonify({"error": "الملعب غير موجود"}), 404
    # Matches keep their free-text venue name (venue_ar/venue_en); only the
    # directory link is cleared. This mirrors the FK's ON DELETE SET NULL and
    # works even where SQLite foreign-key enforcement is off.
    Match.query.filter_by(venue_id=vid).update({"venue_id": None})
    db.session.delete(v)
    db.session.commit()
    return jsonify({"deleted": vid})


# ── venue cleanup: link free-text match venues to the directory ─────────────
# Years of free-text entry left one ground under many spellings. The admin
# reviews suggested groups and links each one to a directory venue. Linking only
# sets Match.venue_id — the typed text is kept — so every link can be undone.

# A match's venue text as typed: the Arabic name, else the English one, trimmed.
_VENUE_TEXT = sa.func.trim(sa.func.coalesce(
    sa.func.nullif(sa.func.trim(Match.venue_ar), ""), Match.venue_en))


def _texts_from(j: dict) -> list[str]:
    texts = j.get("texts")
    if not isinstance(texts, list):
        return []
    # Kept exactly as the cleanup listing returned them (already SQL-trimmed), so
    # the IN() below matches the same rows.
    return sorted({t for t in texts if isinstance(t, str) and t.strip()})


def _matches_with_texts(texts: list[str]):
    return Match.query.filter(Match.deleted_at.is_(None), _VENUE_TEXT.in_(texts))


@admin_bp.get("/api/admin/venue-cleanup")
@auth.role_required("editor")
def venue_cleanup():
    rows = (db.session.query(_VENUE_TEXT, Match.venue_id, sa.func.count(Match.id))
            .filter(Match.deleted_at.is_(None))
            .group_by(_VENUE_TEXT, Match.venue_id).all())
    counts: dict[str, int] = {}
    linked: dict[str, dict[int, int]] = {}
    for text, vid, n in rows:
        if not text:
            continue
        counts[text] = counts.get(text, 0) + n
        if vid is not None:
            linked.setdefault(text, {})[vid] = linked.get(text, {}).get(vid, 0) + n

    venues = Venue.query.order_by(Venue.name_ar, Venue.name_en, Venue.id).all()
    vtuples = [(v.id, v.name_ar, v.name_en) for v in venues]
    groups, maybe = venue_names.group_names(counts)

    out = []
    for i, names in enumerate(groups):
        spellings = [{
            "text": n,
            "count": counts[n],
            "linked": [{"venue_id": vid, "count": c} for vid, c in linked.get(n, {}).items()],
        } for n in names]
        total = sum(s["count"] for s in spellings)
        done = sum(c["count"] for s in spellings for c in s["linked"])
        # An already-linked spelling is the strongest hint for the rest of its group.
        hint = next((s["linked"][0]["venue_id"] for s in spellings if s["linked"]), None)
        out.append({
            "id": i,
            "main": names[0],
            "total": total,
            "linked": done,
            "suggested_venue_id": hint or venue_names.best_venue(names, vtuples),
            "spellings": spellings,
            "maybe": [],
        })
    for a, b in maybe:
        out[a]["maybe"].append(b)
        out[b]["maybe"].append(a)

    return jsonify({
        "stats": {
            "matches": sum(counts.values()),
            "linked": sum(n for d in linked.values() for n in d.values()),
            "spellings": len(counts),
            "groups": len(groups),
        },
        "venues": [_venue_dto(v) for v in venues],
        "groups": out,
    })


@admin_bp.post("/api/admin/venue-cleanup/link")
@auth.role_required("editor")
def venue_cleanup_link():
    """Link every match typed with one of ``texts`` to a directory venue —
    ``venue_id``, or a ``new_venue`` {name_ar, name_en, url} created here (no
    push notification: this is housekeeping, not a new ground)."""
    j = request.get_json(silent=True) or {}
    texts = _texts_from(j)
    if not texts:
        return jsonify({"error": "اختر اسمًا واحدًا على الأقل"}), 400

    if j.get("venue_id") is not None:
        try:
            venue = db.session.get(Venue, int(j["venue_id"]))
        except (TypeError, ValueError):
            return jsonify({"error": "الملعب غير موجود"}), 404
        if venue is None:
            return jsonify({"error": "الملعب غير موجود"}), 404
    else:
        nv = j.get("new_venue") or {}
        name_ar = (nv.get("name_ar") or "").strip() or None
        name_en = (nv.get("name_en") or "").strip() or None
        if not (name_ar or name_en):
            return jsonify({"error": "اسم الملعب مطلوب"}), 400
        venue = Venue(name_ar=name_ar, name_en=name_en, url=(nv.get("url") or "").strip() or None)
        db.session.add(venue)
        db.session.flush()

    n = _matches_with_texts(texts).update({"venue_id": venue.id}, synchronize_session=False)
    db.session.commit()
    return jsonify({"linked": n, "venue": _venue_dto(venue)})


@admin_bp.post("/api/admin/venue-cleanup/unlink")
@auth.role_required("editor")
def venue_cleanup_unlink():
    """Undo a link: clear venue_id on the matches typed with ``texts``."""
    texts = _texts_from(request.get_json(silent=True) or {})
    if not texts:
        return jsonify({"error": "اختر اسمًا واحدًا على الأقل"}), 400
    n = _matches_with_texts(texts).update({"venue_id": None}, synchronize_session=False)
    db.session.commit()
    return jsonify({"unlinked": n})


@admin_bp.post("/api/admin/venues/<int:vid>/merge")
@auth.role_required("editor")
def merge_venue(vid: int):
    """Fold a duplicate directory venue into another: its matches move to
    ``into``, which inherits the map link and booking contact if it has none,
    then it is deleted."""
    into_id = (request.get_json(silent=True) or {}).get("into")
    src = db.session.get(Venue, vid)
    try:
        dst = db.session.get(Venue, int(into_id)) if into_id is not None else None
    except (TypeError, ValueError):
        dst = None
    if src is None or dst is None:
        return jsonify({"error": "الملعب غير موجود"}), 404
    if src.id == dst.id:
        return jsonify({"error": "لا يمكن دمج الملعب في نفسه"}), 400
    n = Match.query.filter_by(venue_id=src.id).update({"venue_id": dst.id}, synchronize_session=False)
    if not dst.url and src.url:
        dst.url = src.url
    if not dst.name_en and src.name_en:
        dst.name_en = src.name_en
    # The booking contact moves as a pair: a name from one venue and a number
    # from the other could point a renter at the wrong person.
    if not (dst.manager_name or dst.manager_whatsapp):
        dst.manager_name, dst.manager_whatsapp = src.manager_name, src.manager_whatsapp
    db.session.delete(src)
    db.session.commit()
    return jsonify({"moved": n, "venue": _venue_dto(dst)})


# ── ads ──────────────────────────────────────────────────────────────────────
# The interstitial's fields: a name, an optional image, and any of several
# contact/links shown as buttons. No notification — an ad is not news.

# Optional string columns, set together on create and update. `name` is handled
# apart (required); dates, `active` and `weight` are handled by type.
_AD_STR_FIELDS = (
    "image", "youtube_video", "facebook_link", "mobile_number",
    "whatsapp_number", "location", "location_url", "link",
)


def _ad_weight(v) -> int:
    try:
        return max(1, int(v))
    except (TypeError, ValueError):
        return 1


_AD_PLACEMENTS = ("interstitial", "feed", "both")


def _ad_placement(v) -> str:
    return v if v in _AD_PLACEMENTS else "interstitial"


def _ad_position(v) -> int:
    try:
        return max(1, int(v))
    except (TypeError, ValueError):
        return 3


def _ad_repeat(v) -> int | None:
    if v is None or v == "":
        return None
    try:
        return max(1, int(v))
    except (TypeError, ValueError):
        return None


_AD_FORMATS = ("banner", "square")


def _ad_format(v) -> str:
    return v if v in _AD_FORMATS else "banner"


# ── Ad field checks ──
# The clients scheme-check every link before opening it and silently drop one
# they can't open, so a mistyped link used to save fine and then the ad's button
# just never appeared. Checking here tells the admin on save instead. Only the
# fields in the request are checked, so an old ad with a bad value can still be
# switched on/off; editing that field asks for a valid one.

_AD_LINK_LABELS = {
    "link": "الرابط", "facebook_link": "رابط فيسبوك",
    "youtube_video": "رابط يوتيوب", "location_url": "رابط الموقع على الخريطة",
}
_AD_PHONE_LABELS = {"mobile_number": "رقم الموبايل", "whatsapp_number": "رقم واتساب"}
# What both clients will open: http(s), tel:, mailto:, or a bare domain
# ("example.com/page"), which they open as https.
_AD_LINK_RE = re.compile(
    r"(https?://[^\s/]+\S*|tel:\+?[\d\s-]{3,}|mailto:\S+@\S+"
    r"|[a-z0-9-]+(\.[a-z0-9-]+)+([/?#]\S*)?)", re.I)
_AD_IMAGE_RE = re.compile(r"https?://[^\s/]+\S*", re.I)
_AD_PHONE_RE = re.compile(r"\+?[\d\s()-]+")
# Arabic-Indic and Persian digits typed on an Arabic keyboard. The clients keep
# ASCII digits only when building tel:/wa.me links, so these would vanish.
_EASTERN_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _ad_phone(v) -> str | None:
    s = (v or "").strip().translate(_EASTERN_DIGITS)
    return s or None


def _ad_bad_date(j: dict) -> str | None:
    """An error for a date in the body that isn't a real YYYY-MM-DD date.

    _parse_date turns garbage into None, which would quietly clear the date."""
    for k, label in (("start_date", "تاريخ البدء"), ("expire_date", "تاريخ الانتهاء")):
        v = j.get(k)
        if v not in (None, ""):
            try:
                date.fromisoformat(str(v))
            except ValueError:
                return f"{label} غير صحيح"
    return None


def _ad_errors(ad: Ad, keys) -> str | None:
    """The first problem with the fields named in `keys`, as the admin's message."""
    for k, label in _AD_LINK_LABELS.items():
        v = getattr(ad, k)
        if k in keys and v and not _AD_LINK_RE.fullmatch(v.strip()):
            return f"{label} غير صحيح — يجب أن يبدأ بـ https://"
    if "image" in keys and ad.image and not _AD_IMAGE_RE.fullmatch(ad.image.strip()):
        return "رابط الصورة غير صحيح — ارفع الصورة أو استخدم رابطًا يبدأ بـ https://"
    for k, label in _AD_PHONE_LABELS.items():
        v = getattr(ad, k)
        if k in keys and v and (not _AD_PHONE_RE.fullmatch(v)
                                or sum(c.isdigit() for c in v) < 6):
            return f"{label} غير صحيح — أرقام فقط، مثل 01012345678"
    if (("start_date" in keys or "expire_date" in keys)
            and ad.start_date and ad.expire_date and ad.expire_date < ad.start_date):
        return "تاريخ الانتهاء قبل تاريخ البدء"
    return None


def _ad_dto(a: Ad) -> dict:
    return {
        "id": a.id, "name": a.name, "image": a.image,
        "youtube_video": a.youtube_video, "facebook_link": a.facebook_link,
        "mobile_number": a.mobile_number, "whatsapp_number": a.whatsapp_number,
        "location": a.location, "location_url": a.location_url, "link": a.link,
        "active": a.active, "weight": a.weight, "placement": a.placement,
        "feed_position": a.feed_position, "feed_repeat": a.feed_repeat,
        "format": a.format,
        "start_date": a.start_date.isoformat() if a.start_date else None,
        "expire_date": a.expire_date.isoformat() if a.expire_date else None,
    }


@admin_bp.get("/api/admin/ads")
@auth.role_required("editor")
def list_ads():
    items = Ad.query.order_by(Ad.id.desc()).all()
    return jsonify({"ads": [_ad_dto(a) for a in items]})


@admin_bp.post("/api/admin/ads")
@auth.role_required("editor")
def create_ad():
    j = request.get_json(silent=True) or {}
    name = (j.get("name") or "").strip()
    if not name:
        return jsonify({"error": "اسم الإعلان مطلوب"}), 400
    if (err := _ad_bad_date(j)):
        return jsonify({"error": err}), 400
    ad = Ad(
        name=name,
        start_date=_parse_date(j.get("start_date"), default_today=False),
        expire_date=_parse_date(j.get("expire_date"), default_today=False),
        active=bool(j.get("active", True)),
        weight=_ad_weight(j.get("weight", 1)),
        placement=_ad_placement(j.get("placement")),
        feed_position=_ad_position(j.get("feed_position", 3)),
        feed_repeat=_ad_repeat(j.get("feed_repeat")),
        format=_ad_format(j.get("format")),
    )
    for k in _AD_STR_FIELDS:
        setattr(ad, k, (j.get(k) or None))
    for k in _AD_PHONE_LABELS:
        setattr(ad, k, _ad_phone(getattr(ad, k)))
    # Every field is new on create, so every one is checked.
    if (err := _ad_errors(ad, _AD_STR_FIELDS + ("start_date", "expire_date"))):
        return jsonify({"error": err}), 400
    db.session.add(ad)
    db.session.commit()
    return jsonify({"ad": _ad_dto(ad)}), 201


@admin_bp.patch("/api/admin/ads/<int:aid>")
@auth.role_required("editor")
def update_ad(aid: int):
    ad = db.session.get(Ad, aid)
    if ad is None:
        return jsonify({"error": "الإعلان غير موجود"}), 404
    j = request.get_json(silent=True) or {}
    if (err := _ad_bad_date(j)):
        return jsonify({"error": err}), 400
    if "name" in j:
        name = (j.get("name") or "").strip()
        if not name:
            return jsonify({"error": "اسم الإعلان مطلوب"}), 400
        ad.name = name
    for k in _AD_STR_FIELDS:
        if k in j:
            setattr(ad, k, (j.get(k) or None))
    for k in _AD_PHONE_LABELS:
        if k in j:
            setattr(ad, k, _ad_phone(getattr(ad, k)))
    if "start_date" in j:
        ad.start_date = _parse_date(j.get("start_date"), default_today=False)
    if "expire_date" in j:
        ad.expire_date = _parse_date(j.get("expire_date"), default_today=False)
    if "active" in j:
        ad.active = bool(j.get("active"))
    if "weight" in j:
        ad.weight = _ad_weight(j.get("weight"))
    if "placement" in j:
        ad.placement = _ad_placement(j.get("placement"))
    if "feed_position" in j:
        ad.feed_position = _ad_position(j.get("feed_position"))
    if "feed_repeat" in j:
        ad.feed_repeat = _ad_repeat(j.get("feed_repeat"))
    if "format" in j:
        ad.format = _ad_format(j.get("format"))
    if (err := _ad_errors(ad, j.keys())):
        db.session.rollback()
        return jsonify({"error": err}), 400
    db.session.commit()
    return jsonify({"ad": _ad_dto(ad)})


@admin_bp.delete("/api/admin/ads/<int:aid>")
@auth.role_required("editor")
def delete_ad(aid: int):
    ad = db.session.get(Ad, aid)
    if ad is None:
        return jsonify({"error": "الإعلان غير موجود"}), 404
    db.session.delete(ad)
    db.session.commit()
    return jsonify({"deleted": aid})


# ── First-party ad analytics ─────────────────────────────────────────────────
# Public, fire-and-forget: the clients record an impression when an ad is shown
# and a click when a CTA is tapped. One row per event (see AdEvent) so we can
# report per-ad totals and daily trends without a third-party SDK.

# A device's repeat of the same event inside this window is not counted: the
# same ad seen again on the next scroll or reload is not a new impression, and a
# double tap is one click. Per placement, so a feed view and an interstitial
# view of one ad still count apart. Spoofable (a client can send any id), so it
# cleans honest double counting; the rate limits stay the guard against abuse.
_AD_REPEAT_WINDOW = {"impression": timedelta(minutes=30),
                     "click": timedelta(minutes=1)}
_DEVICE_ID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")


def _record_ad_event(ad_id: int, kind: str):
    # Skip unknown ids quietly so a stale cached ad can't spam 404s meaningfully.
    if db.session.get(Ad, ad_id) is None:
        return jsonify({"ok": False}), 404
    j = request.get_json(silent=True) or {}
    platform = ((j.get("platform") or "").strip() or None)
    if platform:
        platform = platform[:16]
    placement = ((j.get("placement") or "").strip() or None)
    if placement:
        placement = placement[:16]
    device = (j.get("device_id") or "").strip()
    device = device if _DEVICE_ID_RE.fullmatch(device) else None
    if device:
        recent = (db.session.query(AdEvent.id)
                  .filter(AdEvent.device_id == device, AdEvent.ad_id == ad_id,
                          AdEvent.kind == kind,
                          AdEvent.placement.is_(None) if placement is None
                          else AdEvent.placement == placement,
                          AdEvent.created_at >= datetime.utcnow() - _AD_REPEAT_WINDOW[kind])
                  .first())
        if recent is not None:
            return jsonify({"ok": True, "counted": False})
    db.session.add(AdEvent(ad_id=ad_id, kind=kind, platform=platform,
                           placement=placement, device_id=device))
    db.session.commit()
    return jsonify({"ok": True, "counted": True})


@admin_bp.post("/api/ads/<int:ad_id>/impression")
@limiter.limit("300 per minute")
def ad_impression(ad_id: int):
    return _record_ad_event(ad_id, "impression")


@admin_bp.post("/api/ads/<int:ad_id>/click")
@limiter.limit("120 per minute")
def ad_click(ad_id: int):
    return _record_ad_event(ad_id, "click")


@admin_bp.get("/api/admin/ads/stats")
@auth.role_required("editor")
def ad_stats():
    """Per-ad impression/click totals + a 30-day daily series (impr & clicks).

    Totals add the raw events to the per-day counts old events were folded into
    (see services/ad_rollup), so they cover an ad's whole history."""
    ad_rollup.maybe_rollup()

    totals: dict[int, dict[str, int]] = {}
    for ad_id, kind, n in (
        db.session.query(AdEvent.ad_id, AdEvent.kind, sa.func.count())
        .group_by(AdEvent.ad_id, AdEvent.kind)
    ):
        row = totals.setdefault(ad_id, {"impressions": 0, "clicks": 0})
        if kind == "impression":
            row["impressions"] += n
        elif kind == "click":
            row["clicks"] += n
    for ad_id, imp, clk in (
        db.session.query(AdDailyStat.ad_id, sa.func.sum(AdDailyStat.impressions),
                         sa.func.sum(AdDailyStat.clicks))
        .group_by(AdDailyStat.ad_id)
    ):
        row = totals.setdefault(ad_id, {"impressions": 0, "clicks": 0})
        row["impressions"] += int(imp or 0)
        row["clicks"] += int(clk or 0)

    ads_out = []
    for a in Ad.query.order_by(Ad.id.desc()).all():
        t = totals.get(a.id, {"impressions": 0, "clicks": 0})
        imp, clk = t["impressions"], t["clicks"]
        ads_out.append({
            "id": a.id,
            "name": a.name,
            "impressions": imp,
            "clicks": clk,
            "ctr": round(clk / imp * 100, 1) if imp else 0.0,
        })

    # Days are Cairo days (events are stored in UTC, which is still on yesterday
    # for the first 2-3 hours of a Cairo day). SQL counts per UTC hour, which
    # works the same on MySQL and SQLite, and Python moves each hour to its
    # Cairo date — so DST is handled by zoneinfo, not by a fixed offset.
    # The window is inside RETENTION_DAYS, so raw events cover it whole.
    start_day = today_local() - timedelta(days=29)
    since = ad_rollup.cairo_midnight_utc(start_day)
    hour = ad_rollup.utc_hour_bucket(AdEvent.created_at)
    daily: dict[str, dict[str, int]] = {}
    for h, kind, n in (
        db.session.query(hour, AdEvent.kind, sa.func.count())
        .filter(AdEvent.created_at >= since)
        .group_by(hour, AdEvent.kind)
    ):
        row = daily.setdefault(ad_rollup.cairo_day_of(h).isoformat(),
                               {"impressions": 0, "clicks": 0})
        if kind == "impression":
            row["impressions"] += n
        elif kind == "click":
            row["clicks"] += n
    # Zero-fill every calendar day in the window so the chart has one point per
    # day (quiet days read as 0) and each bar maps to a real date — sparse output
    # would collapse gaps and make per-day values unreadable.
    daily_out = []
    for i in range(30):
        key = (start_day + timedelta(days=i)).isoformat()
        v = daily.get(key, {"impressions": 0, "clicks": 0})
        daily_out.append({"date": key, "impressions": v["impressions"],
                          "clicks": v["clicks"]})

    # Split by surface (feed vs interstitial) so the two placements can be
    # compared. Older events have a null placement -> grouped as "unknown".
    by_placement: dict[str, dict[str, int]] = {}
    for placement, kind, n in (
        db.session.query(AdEvent.placement, AdEvent.kind, sa.func.count())
        .group_by(AdEvent.placement, AdEvent.kind)
    ):
        row = by_placement.setdefault(placement or "unknown",
                                      {"impressions": 0, "clicks": 0})
        if kind == "impression":
            row["impressions"] += n
        elif kind == "click":
            row["clicks"] += n
    for placement, imp, clk in (
        db.session.query(AdDailyStat.placement, sa.func.sum(AdDailyStat.impressions),
                         sa.func.sum(AdDailyStat.clicks))
        .group_by(AdDailyStat.placement)
    ):
        row = by_placement.setdefault(placement or "unknown",
                                      {"impressions": 0, "clicks": 0})
        row["impressions"] += int(imp or 0)
        row["clicks"] += int(clk or 0)
    placement_out = [{"placement": k, **v} for k, v in sorted(by_placement.items())]

    return jsonify({"ads": ads_out, "daily": daily_out, "by_placement": placement_out})


# ── One ad's stats over a date range (the report for the advertiser) ──────────

_AD_RANGE_MAX_DAYS = 366


def _ad_range(ad: Ad) -> tuple[date, date] | str:
    """The Cairo-date range from ?from=&to=, or an error message.

    Defaults to the ad's campaign: its start (else the day it was created) up to
    today, or its end date if that has passed."""
    today = today_local()
    created = (ad.created_at.replace(tzinfo=timezone.utc)
               .astimezone(local_tz()).date()) if ad.created_at else today
    default_to = min(today, ad.expire_date) if ad.expire_date else today
    default_from = min(ad.start_date or created, default_to)
    try:
        frm = date.fromisoformat(request.args["from"]) if request.args.get("from") else default_from
        to = date.fromisoformat(request.args["to"]) if request.args.get("to") else default_to
    except ValueError:
        return "التاريخ غير صحيح"
    if to < frm:
        return "تاريخ النهاية قبل تاريخ البداية"
    if (to - frm).days >= _AD_RANGE_MAX_DAYS:
        return f"المدة أطول من {_AD_RANGE_MAX_DAYS} يومًا"
    return frm, to


def _ad_range_stats(ad: Ad, frm: date, to: date) -> dict:
    """Daily (Cairo) views and clicks for one ad, with the split by platform and
    by placement. Reads raw events and the per-day rows older events were folded
    into, so any range in the ad's history is complete."""
    days: dict[date, list[int]] = {}
    by_platform: dict[str, list[int]] = {}
    by_placement: dict[str, list[int]] = {}

    def add(day: date, kind_idx: int, platform: str | None, placement: str | None, n: int):
        for table, key in ((days, day), (by_platform, platform or ""),
                           (by_placement, placement or "")):
            table.setdefault(key, [0, 0])[kind_idx] += n

    hour = ad_rollup.utc_hour_bucket(AdEvent.created_at)
    for h, kind, platform, placement, n in (
        db.session.query(hour, AdEvent.kind, AdEvent.platform, AdEvent.placement,
                         sa.func.count())
        .filter(AdEvent.ad_id == ad.id,
                AdEvent.created_at >= ad_rollup.cairo_midnight_utc(frm),
                AdEvent.created_at < ad_rollup.cairo_midnight_utc(to + timedelta(days=1)))
        .group_by(hour, AdEvent.kind, AdEvent.platform, AdEvent.placement)
    ):
        add(ad_rollup.cairo_day_of(h), 0 if kind == "impression" else 1,
            platform, placement, n)
    for r in AdDailyStat.query.filter(AdDailyStat.ad_id == ad.id,
                                      AdDailyStat.day.between(frm, to)):
        add(r.day, 0, r.platform, r.placement, r.impressions)
        add(r.day, 1, r.platform, r.placement, r.clicks)

    def ctr(imp: int, clk: int) -> float:
        return round(clk / imp * 100, 1) if imp else 0.0

    def split(table: dict[str, list[int]]) -> list[dict]:
        rows = [{"key": k or "unknown", "impressions": v[0], "clicks": v[1],
                 "ctr": ctr(*v)} for k, v in table.items() if v[0] or v[1]]
        return sorted(rows, key=lambda r: -r["impressions"])

    daily = []
    d = frm
    while d <= to:  # zero-filled: one row per day, quiet days read 0
        imp, clk = days.get(d, (0, 0))
        daily.append({"date": d.isoformat(), "impressions": imp, "clicks": clk})
        d += timedelta(days=1)
    imp = sum(r["impressions"] for r in daily)
    clk = sum(r["clicks"] for r in daily)
    return {
        "ad": {"id": ad.id, "name": ad.name,
               "start_date": ad.start_date.isoformat() if ad.start_date else None,
               "expire_date": ad.expire_date.isoformat() if ad.expire_date else None},
        "from": frm.isoformat(), "to": to.isoformat(),
        "totals": {"impressions": imp, "clicks": clk, "ctr": ctr(imp, clk)},
        "by_platform": split(by_platform),
        "by_placement": split(by_placement),
        "daily": daily,
    }


def _one_ad_stats(aid: int) -> dict | tuple:
    ad = db.session.get(Ad, aid)
    if ad is None:
        return jsonify({"error": "الإعلان غير موجود"}), 404
    rng = _ad_range(ad)
    if isinstance(rng, str):
        return jsonify({"error": rng}), 400
    ad_rollup.maybe_rollup()
    return _ad_range_stats(ad, *rng)


@admin_bp.get("/api/admin/ads/<int:aid>/stats")
@auth.role_required("editor")
def ad_range_stats(aid: int):
    out = _one_ad_stats(aid)
    return out if isinstance(out, tuple) else jsonify(out)


# Labels for the CSV, which goes to the advertiser (Arabic / English).
_CSV_PLATFORM = {"web": "الموقع / Website", "android": "تطبيق أندرويد / Android app",
                 "ios": "تطبيق iPhone / iPhone app", "unknown": "غير معروف / Unknown"}
_CSV_PLACEMENT = {"interstitial": "ملء الشاشة / Fullscreen",
                  "feed": "بين المباريات / In the match feed",
                  "ads_page": "صفحة الإعلانات / Ads page", "unknown": "غير معروف / Unknown"}


@admin_bp.get("/api/admin/ads/<int:aid>/stats.csv")
@auth.role_required("editor")
def ad_range_stats_csv(aid: int):
    out = _one_ad_stats(aid)
    if isinstance(out, tuple):
        return out
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([out["ad"]["name"], f'{out["from"]} → {out["to"]}'])
    w.writerow([])
    head = ["المشاهدات / Views", "النقرات / Clicks", "نسبة النقر % / CTR %"]
    w.writerow(["التاريخ / Date", *head])
    for r in out["daily"]:
        w.writerow([r["date"], r["impressions"], r["clicks"],
                    round(r["clicks"] / r["impressions"] * 100, 1) if r["impressions"] else 0])
    t = out["totals"]
    w.writerow(["الإجمالي / Total", t["impressions"], t["clicks"], t["ctr"]])
    for title, rows, labels in (("المنصة / Platform", out["by_platform"], _CSV_PLATFORM),
                                ("مكان الظهور / Placement", out["by_placement"], _CSV_PLACEMENT)):
        w.writerow([])
        w.writerow([title, *head])
        for r in rows:
            w.writerow([labels.get(r["key"], r["key"]), r["impressions"], r["clicks"], r["ctr"]])
    # BOM: Excel opens UTF-8 CSV as Arabic text only with it.
    body = "\ufeff" + buf.getvalue()
    name = f'ad-{aid}-{out["from"]}-{out["to"]}.csv'
    return Response(body, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ── ad frequency (shared by web and Android) ─────────────────────────────────

# Upper bounds keep a typo from hiding ads for days or locking users in.
_AD_GAP_MAX_MINUTES = 24 * 60
_AD_COUNTDOWN_MAX_SECONDS = 30


def _bounded_int(v, lo: int, hi: int) -> int | None:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if lo <= n <= hi else None


@admin_bp.get("/api/admin/ad-settings")
@auth.role_required("editor")
def get_ad_settings():
    return jsonify({"ad_settings": ad_settings_dto(db.session.get(AdSettings, 1))})


@admin_bp.put("/api/admin/ad-settings")
@auth.role_required("editor")
def set_ad_settings():
    j = request.get_json(silent=True) or {}
    s = db.session.get(AdSettings, 1)
    if s is None:
        s = AdSettings(id=1,
                       interstitial_gap_minutes=AdSettings.DEFAULT_GAP_MINUTES,
                       countdown_seconds=AdSettings.DEFAULT_COUNTDOWN_SECONDS)
        db.session.add(s)
    if "interstitial_gap_minutes" in j:
        gap = _bounded_int(j.get("interstitial_gap_minutes"), 0, _AD_GAP_MAX_MINUTES)
        if gap is None:
            return jsonify({"error": f"المدة بين الإعلانات من 0 إلى {_AD_GAP_MAX_MINUTES} دقيقة"}), 400
        s.interstitial_gap_minutes = gap
    if "countdown_seconds" in j:
        cd = _bounded_int(j.get("countdown_seconds"), 0, _AD_COUNTDOWN_MAX_SECONDS)
        if cd is None:
            return jsonify({"error": f"العداد من 0 إلى {_AD_COUNTDOWN_MAX_SECONDS} ثانية"}), 400
        s.countdown_seconds = cd
    db.session.commit()
    return jsonify({"ad_settings": ad_settings_dto(s)})


# ── app version gate ─────────────────────────────────────────────────────────

def _app_version_dto(av: AppVersion | None) -> dict:
    return {
        "version_code": av.version_code if av else "1",
        "version_name": av.version_name if av else "1.0.0",
        "force_update": av.force_update if av else False,
    }


@admin_bp.get("/api/admin/app-version")
@auth.role_required("editor")
def get_app_version():
    av = AppVersion.query.filter_by(platform="android").first()
    return jsonify({"app_version": _app_version_dto(av)})


@admin_bp.put("/api/admin/app-version")
@auth.role_required("superadmin")
def set_app_version():
    """Upsert the Android release gate. Set version_code to the build number of
    the release you just published to Google Play; users on an older build then
    see the update dialog on next launch."""
    j = request.get_json(silent=True) or {}
    code = str(j.get("version_code") or "").strip()
    name = str(j.get("version_name") or "").strip()
    if not code.isdigit():
        return jsonify({"error": "رقم الإصدار (version_code) يجب أن يكون رقمًا"}), 400
    if not name:
        return jsonify({"error": "اسم الإصدار (version_name) مطلوب"}), 400

    av = AppVersion.query.filter_by(platform="android").first()
    if av is None:
        av = AppVersion(platform="android", version_code=code, version_name=name)
        db.session.add(av)
    else:
        av.version_code = code
        av.version_name = name
    av.force_update = bool(j.get("force_update"))
    db.session.commit()
    return jsonify({"app_version": _app_version_dto(av)})


def _push_token(j: dict) -> str | None:
    """A plausible FCM registration token from the body, or None.

    Tokens are ~140-200 char URL-safe strings; reject anything implausible before
    spending FCM API calls on it (abuse/amplification guard)."""
    token = (j.get("token") or "").strip()
    return token if 100 <= len(token) <= 400 else None


@admin_bp.post("/api/push/subscribe")
@limiter.limit("30 per minute")
def push_subscribe():
    """Public: a web client posts its FCM token to join the always-on topics.

    News and venues broadcast to everyone. Round results are per-competition now
    (Phase 2) — those are joined via /api/push/follow, not here."""
    token = _push_token(request.get_json(silent=True) or {})
    if not token:
        return jsonify({"error": "token is required"}), 400
    results = {
        topic: notifications.subscribe_token_to_topic(token, topic)
        for topic in (notifications.TOPIC_NEWS, notifications.TOPIC_VENUES)
    }
    return jsonify({"subscribed": results})


@admin_bp.post("/api/push/follow")
@limiter.limit("60 per minute")
def push_follow():
    """Public: subscribe a web client's token to one competition's round-results
    topic (the user tapped "follow" on that league). Idempotent."""
    j = request.get_json(silent=True) or {}
    token = _push_token(j)
    if not token:
        return jsonify({"error": "token is required"}), 400
    try:
        cid = int(j.get("competition_id"))
    except (TypeError, ValueError):
        cid = 0
    if cid <= 0:
        return jsonify({"error": "competition_id is required"}), 400
    result = notifications.subscribe_token_to_topic(token, notifications.competition_topic(cid))
    return jsonify({"followed": cid, "result": result})


@admin_bp.post("/api/push/unfollow")
@limiter.limit("60 per minute")
def push_unfollow():
    """Public: unsubscribe a web client's token from one competition's topic."""
    j = request.get_json(silent=True) or {}
    token = _push_token(j)
    if not token:
        return jsonify({"error": "token is required"}), 400
    try:
        cid = int(j.get("competition_id"))
    except (TypeError, ValueError):
        cid = 0
    if cid <= 0:
        return jsonify({"error": "competition_id is required"}), 400
    result = notifications.unsubscribe_token_from_topic(token, notifications.competition_topic(cid))
    return jsonify({"unfollowed": cid, "result": result})


@admin_bp.post("/api/push/follow-team")
@limiter.limit("60 per minute")
def push_follow_team():
    """Public: subscribe a web client's token to one team's results topic (the
    user tapped "follow" on that team). Idempotent. The native app subscribes to
    team_<id> itself via the FCM SDK; web has no client-side topic API, so it
    routes the follow through the server here."""
    j = request.get_json(silent=True) or {}
    token = _push_token(j)
    if not token:
        return jsonify({"error": "token is required"}), 400
    try:
        tid = int(j.get("team_id"))
    except (TypeError, ValueError):
        tid = 0
    if tid <= 0:
        return jsonify({"error": "team_id is required"}), 400
    result = notifications.subscribe_token_to_topic(token, notifications.team_topic(tid))
    return jsonify({"followed_team": tid, "result": result})


@admin_bp.post("/api/push/unfollow-team")
@limiter.limit("60 per minute")
def push_unfollow_team():
    """Public: unsubscribe a web client's token from one team's topic."""
    j = request.get_json(silent=True) or {}
    token = _push_token(j)
    if not token:
        return jsonify({"error": "token is required"}), 400
    try:
        tid = int(j.get("team_id"))
    except (TypeError, ValueError):
        tid = 0
    if tid <= 0:
        return jsonify({"error": "team_id is required"}), 400
    result = notifications.unsubscribe_token_from_topic(token, notifications.team_topic(tid))
    return jsonify({"unfollowed_team": tid, "result": result})


@admin_bp.post("/api/push/results-broadcast")
@limiter.limit("60 per minute")
def push_results_broadcast():
    """Public: join or leave the all-competitions results broadcast (TOPIC_RESULTS).

    A device joins while it has NO favourites, so every round still reaches new
    users; it leaves once it follows its first competition/team, after which only
    its followed topics deliver. The web client drives this (it has no client-side
    topic API); the native app manages the same topic itself via the FCM SDK.
    Body: {token, subscribe: bool}."""
    j = request.get_json(silent=True) or {}
    token = _push_token(j)
    if not token:
        return jsonify({"error": "token is required"}), 400
    subscribe = bool(j.get("subscribe", True))
    result = (
        notifications.subscribe_token_to_topic(token, notifications.TOPIC_RESULTS)
        if subscribe
        else notifications.unsubscribe_token_from_topic(token, notifications.TOPIC_RESULTS)
    )
    return jsonify({"results_broadcast": subscribe, "result": result})


# ── follower tally (anonymous, for the admin dashboard) ──────────────────────

# Both clients make ids from letters, digits and dashes (a uuid on the web,
# "a-<hex>" in the app). Anything else is not one of ours.
_DEVICE_ID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
# Far more than anyone follows; stops one device id from adding endless rows.
MAX_FOLLOWS_PER_DEVICE = 200

@admin_bp.post("/api/follows")
@limiter.limit("60 per minute")
def follows_report():
    """Public, anonymous: record that a device followed / unfollowed a competition
    or team, so the admin dashboard can count followers.

    Favourites are a device concept (localStorage / SharedPreferences) and this is
    only a best-effort mirror for the tally — it is deliberately decoupled from FCM
    so both clients report the same way (web routes its topic subscribe through the
    server, native does it in the SDK; both call here purely for counting).

    Body: ``{device_id, kind: "comp"|"team", id, subscribe: bool}``. ``device_id``
    is an anonymous, client-generated per-install id — never an FCM token, never
    personal data. Idempotent via the row's unique constraint."""
    j = request.get_json(silent=True) or {}
    device_id = (j.get("device_id") or "").strip()
    kind = (j.get("kind") or "").strip()
    if not _DEVICE_ID_RE.fullmatch(device_id) or kind not in ("comp", "team"):
        return jsonify({"error": "device_id and kind are required"}), 400
    try:
        target_id = int(j.get("id"))
    except (TypeError, ValueError):
        target_id = 0
    if target_id <= 0:
        return jsonify({"error": "id is required"}), 400

    subscribe = bool(j.get("subscribe", True))
    # Count only things that exist, so made-up ids can't fill the table.
    if subscribe and db.session.get(Competition if kind == "comp" else Team, target_id) is None:
        return jsonify({"error": "not found"}), 404
    try:
        if subscribe:
            exists = DeviceFollow.query.filter_by(
                device_id=device_id, kind=kind, target_id=target_id
            ).first()
            if exists is None:
                if DeviceFollow.query.filter_by(device_id=device_id).count() >= MAX_FOLLOWS_PER_DEVICE:
                    return jsonify({"ok": False, "error": "too many follows"}), 429
                db.session.add(DeviceFollow(
                    device_id=device_id, kind=kind, target_id=target_id))
        else:
            DeviceFollow.query.filter_by(
                device_id=device_id, kind=kind, target_id=target_id
            ).delete()
        db.session.commit()
    except Exception:  # noqa: BLE001 - a tally write must never break a follow
        db.session.rollback()
        return jsonify({"ok": False}), 200
    return jsonify({"ok": True})


# ── global admin search ───────────────────────────────────────────────────────

@admin_bp.get("/api/admin/search")
@auth.login_required
def admin_search():
    """Find a club, team or player by name — so an admin can jump straight to it
    to edit or remove. A team has no name of its own (it is a club + age group),
    so teams are matched by their club's name."""
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify({"clubs": [], "teams": [], "players": [], "coaches": []})

    from app.models import Club, Coach, Player, Team

    like = f"%{q}%"
    clubs = (
        Club.query
        .filter(db.or_(Club.name_ar.ilike(like), Club.name_en.ilike(like)))
        .order_by(Club.name_ar)
        .limit(15).all()
    )
    teams = (
        Team.query.join(Club, Team.club_id == Club.id)
        .filter(db.or_(Club.name_ar.ilike(like), Club.name_en.ilike(like)))
        .order_by(Club.name_ar)
        .limit(20).all()
    )
    players = (
        Player.query
        .filter(db.or_(Player.full_name_ar.ilike(like), Player.full_name_en.ilike(like)))
        .order_by(Player.full_name_ar)
        .limit(20).all()
    )
    coaches = (
        Coach.query
        .filter(db.or_(Coach.full_name_ar.ilike(like), Coach.full_name_en.ilike(like)))
        .order_by(Coach.full_name_ar)
        .limit(20).all()
    )

    def team_label(t) -> str:
        club = (t.club.name_ar or t.club.name_en) if t.club else ""
        age = (t.age_group.name_ar or t.age_group.name_en) if t.age_group else ""
        return " — ".join(x for x in (club, age) if x)

    def current_team_id(p):
        cur = next((r for r in p.registrations if r.end_date is None), None)
        return cur.team_id if cur else None

    def coach_team_id(c):
        # Current stint if any, else the most recent one — the team page where
        # this coach is edited (in the technical-staff section).
        cur = next((tc for tc in c.team_roles if tc.end_date is None), None)
        if cur:
            return cur.team_id
        stints = sorted(c.team_roles, key=lambda tc: tc.start_date or date.min, reverse=True)
        return stints[0].team_id if stints else None

    def player_club(p):
        # The club the player currently plays for (else their most recent one),
        # so a search row is not just a name + birth year.
        cur = next((r for r in p.registrations if r.end_date is None), None)
        if cur is None:
            regs = sorted(p.registrations, key=lambda r: r.start_date or date.min, reverse=True)
            cur = regs[0] if regs else None
        club = cur.team.club if cur and cur.team else None
        return (club.name_ar or club.name_en) if club else None

    def coach_role_and_club(c):
        # A person's actual current post + its club — a team-coaching stint or a
        # club youth-sector role, current first then newest — so "مدرب" is not
        # shown for a doctor or an administrator.
        stints = []
        for tc in c.team_roles:
            club = tc.team.club if tc.team else None
            stints.append((tc.end_date is None, tc.start_date or date.min, tc.role_ar or tc.role_en, club))
        for cs in c.club_roles:
            stints.append((cs.end_date is None, cs.start_date or date.min, cs.role_ar or cs.role_en, cs.club))
        if not stints:
            return None, None
        stints.sort(key=lambda s: (s[0], s[1]), reverse=True)
        _, _, role, club = stints[0]
        return role, ((club.name_ar or club.name_en) if club else None)

    coach_meta = {c.id: coach_role_and_club(c) for c in coaches}

    return jsonify({
        "clubs": [{
            "id": c.id,
            "name": c.name_ar or c.name_en or "",
            "city": c.city_ar or c.city_en or "",
            "logo": c.logo_url,
        } for c in clubs],
        "teams": [{
            "id": t.id,
            "name": team_label(t),
            "logo": t.club.logo_url if t.club else None,
        } for t in teams],
        "players": [{
            "id": p.id,
            "name": p.full_name_ar or p.full_name_en or "",
            "birth_year": p.birth_year,
            "club": player_club(p),
            # Players are edited/removed from their team's roster.
            "team_id": current_team_id(p),
        } for p in players],
        "coaches": [{
            "id": c.id,
            "name": c.full_name_ar or c.full_name_en or "",
            "role": coach_meta[c.id][0],
            "club": coach_meta[c.id][1],
            # The team whose technical-staff section edits this coach.
            "team_id": coach_team_id(c),
        } for c in coaches],
    })


# ── dashboard statistics ─────────────────────────────────────────────────────

@admin_bp.get("/api/admin/stats")
@auth.login_required
def stats():
    """Counts for the dashboard, for any signed-in admin.

    Deliberately no user numbers: push goes to an FCM topic and no device
    tokens are stored, so the backend has no idea how many people use the app
    and any figure here would be invented.

    Optional ``season_id`` / ``competition_id`` query params scope every figure
    to a season or a single competition. A competition implies its season, so
    the filter always resolves to exactly one season; counts that have no
    competition link (news) are scoped by that season's date window instead.
    The full season/competition lists ride along under ``filters`` so the
    dashboard's dropdowns work for every admin, including clerks who cannot
    reach the editor-only management endpoints.
    """
    from app.models import (AgeGroup, Club, Coach, Competition,
                            CompetitionTeam, Match, MatchGoal, Player,
                            PlayerTeam, Season, Stage, Team, TeamCoach)

    season_id = request.args.get("season_id", type=int)
    competition_id = request.args.get("competition_id", type=int)

    seasons = Season.query.order_by(Season.start_date.desc()).all()
    active = next((s for s in seasons if s.is_active), None)
    ages = AgeGroup.query.all()
    age_name = {a.id: (a.name_ar or a.name_en or "") for a in ages}

    all_comps = Competition.query.order_by(Competition.code, Competition.id).all()

    # Resolve the filter to a set of competitions (a competition wins over a
    # season, since it already names one).
    if competition_id:
        comps = [c for c in all_comps if c.id == competition_id]
    elif season_id:
        comps = [c for c in all_comps if c.season_id == season_id]
    else:
        comps = all_comps
    filtered = bool(season_id or competition_id)
    comp_ids = [c.id for c in comps]
    filter_season = (
        next((s for s in seasons if s.id == comps[0].season_id), None)
        if filtered and comps else None
    )

    # Stages of the in-scope competitions, fetched once and grouped, so the
    # per-competition rows below don't run a query each.
    stages = (
        Stage.query.filter(Stage.competition_id.in_(comp_ids)).all()
        if comp_ids else []
    )
    stages_by_comp: dict[int, list[int]] = {}
    for st in stages:
        stages_by_comp.setdefault(st.competition_id, []).append(st.id)
    stage_ids = [st.id for st in stages]

    def scoped_matches():
        return Match.query.filter(
            Match.stage_id.in_(stage_ids), Match.deleted_at.is_(None)
        )

    if filtered:
        team_ids = [
            r[0] for r in db.session.query(CompetitionTeam.team_id)
            .filter(CompetitionTeam.competition_id.in_(comp_ids)).distinct()
        ] if comp_ids else []

        if stage_ids:
            total_matches = scoped_matches().count()
            played = scoped_matches().filter_by(
                status=codes.MATCH_STATUS_COMPLETED).count()
            goals = (
                MatchGoal.query.join(Match, MatchGoal.match_id == Match.id)
                .filter(Match.stage_id.in_(stage_ids), Match.deleted_at.is_(None))
                .count()
            )
            venues = (
                db.session.query(Match.venue_id)
                .filter(Match.stage_id.in_(stage_ids), Match.deleted_at.is_(None),
                        Match.venue_id.isnot(None))
                .distinct().count()
            )
        else:
            total_matches = played = goals = venues = 0

        teams = len(team_ids)
        players = (
            db.session.query(PlayerTeam.player_id)
            .filter(PlayerTeam.team_id.in_(team_ids)).distinct().count()
            if team_ids else 0
        )
        clubs = (
            db.session.query(Team.club_id)
            .filter(Team.id.in_(team_ids)).distinct().count()
            if team_ids else 0
        )
        coaches = (
            db.session.query(TeamCoach.coach_id)
            .filter(TeamCoach.team_id.in_(team_ids)).distinct().count()
            if team_ids else 0
        )
        seasons_count = len({c.season_id for c in comps})
        age_groups = len({c.age_group_id for c in comps if c.age_group_id is not None})
        competitions_count = len(comp_ids)
        # News has no competition link, so it's scoped to the season's dates.
        news = (
            News.query.filter(News.date >= filter_season.start_date,
                              News.date <= filter_season.end_date).count()
            if filter_season else 0
        )
    else:
        # Whole-database totals (the unfiltered dashboard).
        total_matches = Match.query.filter(Match.deleted_at.is_(None)).count()
        played = Match.query.filter(
            Match.deleted_at.is_(None),
            Match.status == codes.MATCH_STATUS_COMPLETED,
        ).count()
        goals = (
            MatchGoal.query.join(Match, MatchGoal.match_id == Match.id)
            .filter(Match.deleted_at.is_(None)).count()
        )
        teams = Team.query.count()
        players = Player.query.count()
        clubs = Club.query.count()
        coaches = Coach.query.count()
        seasons_count = len(seasons)
        age_groups = len(ages)
        competitions_count = len(all_comps)
        news = News.query.count()
        venues = Venue.query.count()

    # Follower tallies from device_follows (anonymous per-install rows). Global,
    # not scoped by the season/competition filter — "most followed" is an overall
    # engagement view, and follows carry no season. Two grouped counts, then names
    # resolved once for the overview lists below.
    comp_follow_counts = dict(
        db.session.query(DeviceFollow.target_id, sa.func.count())
        .filter(DeviceFollow.kind == "comp")
        .group_by(DeviceFollow.target_id).all()
    )
    team_follow_counts = dict(
        db.session.query(DeviceFollow.target_id, sa.func.count())
        .filter(DeviceFollow.kind == "team")
        .group_by(DeviceFollow.target_id).all()
    )
    comp_meta = {c.id: c for c in all_comps}
    comp_follows = sorted(
        [
            {
                "id": cid,
                "name": (comp_meta[cid].name_ar or comp_meta[cid].name_en or ""),
                "sector": (comp_meta[cid].sector_ar or comp_meta[cid].sector_en or ""),
                "age": age_name.get(comp_meta[cid].age_group_id, ""),
                "followers": n,
            }
            for cid, n in comp_follow_counts.items()
            if n and cid in comp_meta
        ],
        key=lambda r: r["followers"], reverse=True,
    )
    team_follows = []
    if team_follow_counts:
        rows = (
            db.session.query(Team.id, Club.name_ar, Club.name_en,
                             AgeGroup.name_ar, AgeGroup.name_en)
            .join(Club, Team.club_id == Club.id)
            .join(AgeGroup, Team.age_group_id == AgeGroup.id)
            .filter(Team.id.in_(list(team_follow_counts.keys())))
            .all()
        )
        team_follows = sorted(
            [
                {
                    "id": tid,
                    "name": (cn_ar or cn_en or ""),
                    "age": (an_ar or an_en or ""),
                    "followers": team_follow_counts.get(tid, 0),
                }
                for tid, cn_ar, cn_en, an_ar, an_en in rows
            ],
            key=lambda r: r["followers"], reverse=True,
        )

    # Per-competition rows, so the dashboard can show where entry is behind.
    # `due` = matches whose day has come (Cairo, today included) still without a
    # result: the real backlog. Future fixtures aren't late, and a postponed or
    # cancelled match has no result to enter. match_date is stored as Cairo time.
    due_before = datetime.combine(today_local() + timedelta(days=1), datetime.min.time())
    per_comp = []
    for c in comps:
        c_stage_ids = stages_by_comp.get(c.id, [])
        if c_stage_ids:
            q = Match.query.filter(
                Match.stage_id.in_(c_stage_ids), Match.deleted_at.is_(None)
            )
            tot = q.count()
            done = q.filter_by(status=codes.MATCH_STATUS_COMPLETED).count()
            due = q.filter(Match.status.in_(("scheduled", "live")),
                           Match.match_date.isnot(None),
                           Match.match_date < due_before).count()
        else:
            tot = done = due = 0
        per_comp.append({
            "id": c.id,
            "name": c.name_ar or c.name_en or "",
            "sector": c.sector_ar or c.sector_en or "",
            "age": age_name.get(c.age_group_id, ""),
            "played": done, "total": tot, "due": due,
            "followers": comp_follow_counts.get(c.id, 0),
        })

    return jsonify({
        "counts": {
            "seasons": seasons_count,
            "age_groups": age_groups,
            "competitions": competitions_count,
            "clubs": clubs,
            "teams": teams,
            "players": players,
            "coaches": coaches,
            "matches": total_matches,
            "goals": goals,
            "news": news,
            "venues": venues,
        },
        "matches": {
            "total": total_matches,
            "played": played,
            "remaining": total_matches - played,
        },
        "averages": {
            # Rounded here so every client shows the same figure.
            "goals_per_match": round(goals / played, 2) if played else 0,
            "players_per_team": round(players / teams, 1) if teams else 0,
            "teams_per_competition": round(
                teams / competitions_count, 1) if competitions_count else 0,
        },
        "active_season": (active.name_ar or active.name_en) if active else None,
        "competitions": per_comp,
        # "Most followed" — anonymous device follows, sorted desc, global (the
        # season/competition filter doesn't scope these).
        "follows": {
            "competitions": comp_follows,
            "teams": team_follows,
        },
        # Full lists for the dashboard's season/competition filter, always
        # returned in full so the dropdowns stay populated under any filter.
        "filters": {
            "seasons": [
                {"id": s.id, "name": s.name_ar or s.name_en or ""}
                for s in seasons
            ],
            "competitions": [
                {"id": c.id, "season_id": c.season_id,
                 "name": c.name_ar or c.name_en or "",
                 "sector": c.sector_ar or c.sector_en or "",
                 "age": age_name.get(c.age_group_id, "")}
                for c in all_comps
            ],
        },
    })
