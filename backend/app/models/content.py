"""Content the app serves that the design doc does not cover.

The current JSON feed carries news, ads and a venue directory, and each has its
own screen in both clients, so they need tables to move off the feed.
"""

from datetime import date, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import TimestampMixin, db


class Venue(TimestampMixin, db.Model):
    __tablename__ = "venues"

    id: Mapped[int] = mapped_column(primary_key=True)

    name_en: Mapped[str | None] = mapped_column(sa.String(160))
    name_ar: Mapped[str | None] = mapped_column(sa.String(160))
    url: Mapped[str | None] = mapped_column(sa.String(1024))  # map link (can be long)
    # Who rents the ground out. The number is stored as wa.me wants it
    # (international digits, e.g. 2010…); see services/venue_contact.
    manager_name: Mapped[str | None] = mapped_column(sa.String(120))
    manager_whatsapp: Mapped[str | None] = mapped_column(sa.String(20))

    def __repr__(self) -> str:
        return f"<Venue {self.id} {self.name_ar or self.name_en}>"


class News(TimestampMixin, db.Model):
    __tablename__ = "news"

    id: Mapped[int] = mapped_column(primary_key=True)

    date: Mapped[date] = mapped_column(sa.Date, nullable=False)
    title_en: Mapped[str | None] = mapped_column(sa.String(255))
    title_ar: Mapped[str | None] = mapped_column(sa.String(255))
    details_en: Mapped[str | None] = mapped_column(sa.Text)
    details_ar: Mapped[str | None] = mapped_column(sa.Text)
    image_url: Mapped[str | None] = mapped_column(sa.String(512))
    images: Mapped[list | None] = mapped_column(sa.JSON)  # gallery URLs
    is_published: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    # When followers were told, so hiding and re-publishing doesn't tell them twice.
    notified_at: Mapped[datetime | None] = mapped_column(sa.DateTime)

    __table_args__ = (sa.Index("ix_news_date", "date"),)


class Ad(TimestampMixin, db.Model):
    __tablename__ = "ads"

    id: Mapped[int] = mapped_column(primary_key=True)

    name: Mapped[str] = mapped_column(sa.String(160), nullable=False)
    image: Mapped[str | None] = mapped_column(sa.String(512))
    youtube_video: Mapped[str | None] = mapped_column(sa.String(512))
    facebook_link: Mapped[str | None] = mapped_column(sa.String(512))
    mobile_number: Mapped[str | None] = mapped_column(sa.String(40))
    whatsapp_number: Mapped[str | None] = mapped_column(sa.String(40))
    location: Mapped[str | None] = mapped_column(sa.String(255))
    location_url: Mapped[str | None] = mapped_column(sa.String(1024))  # map link (can be long)
    link: Mapped[str | None] = mapped_column(sa.String(1024))          # primary tap-through URL
    start_date: Mapped[date | None] = mapped_column(sa.Date)           # campaign start (null = now)
    expire_date: Mapped[date | None] = mapped_column(sa.Date)
    active: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    weight: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=1)  # rotation weight
    # Where the ad runs: interstitial (fullscreen), feed (native card), or both.
    placement: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default="interstitial")
    # Feed card slot: show the native card after the Nth match, counted from the
    # date the home feed lands on (today/nearest). 1 = right after the first match.
    feed_position: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=3)
    # Repeat the feed card every N matches after the first slot. Null = show once.
    feed_repeat: Mapped[int | None] = mapped_column(sa.Integer)
    # Feed creative shape: "banner" (2:1 full-width card) or "square" (1:1 tile
    # shown in a horizontal rail with the other square ads). Only affects the feed
    # surface — the interstitial is always fullscreen regardless of format.
    format: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default="banner")

    __table_args__ = (sa.Index("ix_ads_expire", "expire_date"),)

    def shows_on(self, surface: str) -> bool:
        return self.placement == surface or self.placement == "both"

    def is_live(self, on: date | None = None) -> bool:
        from app.services.local_time import today_local

        d = on or today_local()
        if not self.active:
            return False
        if self.start_date is not None and self.start_date > d:
            return False
        if self.expire_date is not None and self.expire_date < d:
            return False
        return True


class AdSettings(TimestampMixin, db.Model):
    """How often the fullscreen ad may interrupt, shared by web and Android.

    One row (id=1); absent means the defaults below. Kept on the server so both
    clients follow one rule that the admin can tune without an app release."""

    __tablename__ = "ad_settings"

    DEFAULT_GAP_MINUTES = 3
    DEFAULT_COUNTDOWN_SECONDS = 5

    id: Mapped[int] = mapped_column(primary_key=True)
    # Minutes that must pass after one interstitial before the next may show.
    # 0 = show on every competition open.
    interstitial_gap_minutes: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=DEFAULT_GAP_MINUTES)
    # Seconds before the interstitial can be closed.
    countdown_seconds: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=DEFAULT_COUNTDOWN_SECONDS)
    # The Cairo day old ad events were last folded into ad_daily_stats. Read
    # and set under a row lock, so only one worker runs the rollup each day.
    events_rolled_up_on: Mapped[date | None] = mapped_column(sa.Date)


class AdEvent(db.Model):
    """First-party ad analytics: one row per impression or click.

    Written fire-and-forget from the public clients (no auth). An events table
    (rather than counters) keeps the full history so we can report per-ad totals
    and per-day time-series. Deleting an ad removes its events (CASCADE).

    ``device_id`` is the same anonymous per-install id the follow tally uses; it
    lets the server drop a device's repeat events (see _record_ad_event). Null
    on events from older clients, which are kept as they come."""

    __tablename__ = "ad_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    ad_id: Mapped[int] = mapped_column(
        sa.ForeignKey("ads.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(sa.String(16), nullable=False)  # impression | click
    platform: Mapped[str | None] = mapped_column(sa.String(16))       # android | web | ios
    placement: Mapped[str | None] = mapped_column(sa.String(16))      # interstitial | feed
    device_id: Mapped[str | None] = mapped_column(sa.String(64))
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime, nullable=False, default=datetime.utcnow
    )

    __table_args__ = (
        sa.Index("ix_ad_events_ad_kind_ts", "ad_id", "kind", "created_at"),
        # The repeat check: this device's latest event of this kind for this ad.
        sa.Index("ix_ad_events_device", "device_id", "ad_id", "kind", "created_at"),
        # The date-range reads (daily chart, rollup) filter on time alone.
        sa.Index("ix_ad_events_created", "created_at"),
    )


class AdDailyStat(db.Model):
    """Ad events older than the retention window, folded into per-day counts.

    ad_events gets a row per view, so it is never kept forever: services/
    ad_rollup.py moves events older than RETENTION_DAYS here, one row per Cairo
    day, ad, placement and platform, and deletes them. Totals read both tables,
    so the numbers don't change. Empty placement/platform stand for unknown
    (not NULL, so the unique key also holds on MySQL)."""

    __tablename__ = "ad_daily_stats"

    id: Mapped[int] = mapped_column(primary_key=True)
    ad_id: Mapped[int] = mapped_column(
        sa.ForeignKey("ads.id", ondelete="CASCADE"), nullable=False)
    day: Mapped[date] = mapped_column(sa.Date, nullable=False)  # Cairo date
    placement: Mapped[str] = mapped_column(sa.String(16), nullable=False, default="")
    platform: Mapped[str] = mapped_column(sa.String(16), nullable=False, default="")
    impressions: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    clicks: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)

    __table_args__ = (
        sa.UniqueConstraint("ad_id", "day", "placement", "platform",
                            name="uq_ad_daily_stat"),
        sa.Index("ix_ad_daily_stats_day", "day"),
    )


class DeviceFollow(db.Model):
    """One row per (anonymous device, followed competition/team).

    Favourites live on the device (localStorage on web, SharedPreferences in the
    app) — there are no public accounts. This table exists only so the admin can
    see how many devices follow each competition and team; it is written
    best-effort from the public ``/api/follows`` endpoint alongside the client's
    own FCM topic subscription (web via the server, native via the FCM SDK).

    ``device_id`` is an anonymous, client-generated per-install id — never an FCM
    token and never personal data. The unique constraint makes a follow
    idempotent, so a re-asserted subscription on app startup can't double-count.
    """

    __tablename__ = "device_follows"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    kind: Mapped[str] = mapped_column(sa.String(8), nullable=False)  # comp | team
    target_id: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime, nullable=False, default=datetime.utcnow
    )

    __table_args__ = (
        sa.UniqueConstraint(
            "device_id", "kind", "target_id", name="uq_device_follow"
        ),
        # Followers-per-target is the only read (the admin tally), so index it.
        sa.Index("ix_device_follows_target", "kind", "target_id"),
    )


class AppVersion(TimestampMixin, db.Model):
    """Version gate the clients poll on startup."""

    __tablename__ = "app_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(sa.String(20), nullable=False)  # android/web
    version_code: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    version_name: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    force_update: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)

    __table_args__ = (sa.UniqueConstraint("platform", name="uq_app_version_platform"),)
