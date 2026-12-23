import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import codes
from app.models.base import TimestampMixin, code_enum, db


class KnockoutTie(TimestampMixin, db.Model):
    """One tie (مواجهة) of a knockout stage's tree, played over one or two legs.

    A tie is not a match: its matches are created only once both of its teams
    are known (a match needs two teams), and are linked back through
    Match.tie_id / Match.leg. Until then each side is either a fixed team or
    "the winner / loser of an earlier tie", which is what the tree draws.

    Nothing about who went through is stored: services.knockout works it out
    from the matches on read, so correcting a result can never leave a stale
    winner behind.
    """

    __tablename__ = "knockout_ties"

    id: Mapped[int] = mapped_column(primary_key=True)

    stage_id: Mapped[int] = mapped_column(
        sa.ForeignKey("stages.id", ondelete="CASCADE"), nullable=False
    )

    # The number on the organiser's sheet (م ١٧), typed by the admin. One
    # sequence across the whole competition; services.knockout enforces it.
    number: Mapped[int] = mapped_column(sa.SmallInteger, nullable=False)
    # Column of the tree, 1 = the first round. The final is the highest one;
    # round names are counted back from it (see services.knockout.round_name).
    round_no: Mapped[int] = mapped_column(sa.SmallInteger, nullable=False)
    # Top-to-bottom position inside its round, for drawing.
    slot: Mapped[int] = mapped_column(sa.SmallInteger, nullable=False, default=0)
    legs: Mapped[int] = mapped_column(sa.SmallInteger, nullable=False, default=1)
    # The match for third place, between the semi-finals' losers. Drawn beside
    # the final rather than in a column of its own.
    is_third_place: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )

    # Each side: a fixed team, or the winner/loser of an earlier tie, or nothing
    # yet (the admin is still drawing the tree).
    a_team_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("teams.id", ondelete="SET NULL")
    )
    a_from_tie_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("knockout_ties.id", ondelete="SET NULL")
    )
    a_takes: Mapped[str | None] = mapped_column(code_enum(*codes.TIE_TAKES, length=8))
    b_team_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("teams.id", ondelete="SET NULL")
    )
    b_from_tie_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("knockout_ties.id", ondelete="SET NULL")
    )
    b_takes: Mapped[str | None] = mapped_column(code_enum(*codes.TIE_TAKES, length=8))

    stage: Mapped["Stage"] = relationship(back_populates="ties")

    __table_args__ = (
        sa.UniqueConstraint("stage_id", "number", name="uq_knockout_tie_number"),
        sa.CheckConstraint("legs IN (1, 2)", name="ck_knockout_tie_legs"),
        sa.Index("ix_knockout_ties_a_from", "a_from_tie_id"),
        sa.Index("ix_knockout_ties_b_from", "b_from_tie_id"),
    )

    def __repr__(self) -> str:
        return f"<KnockoutTie {self.id} #{self.number} r{self.round_no}>"


class KnockoutRound(TimestampMixin, db.Model):
    """A round name the admin typed over the automatic one («الدور التمهيدي»
    instead of «دور الـ32»). Only overridden rounds have a row. round_no 0 is
    the third-place match."""

    __tablename__ = "knockout_rounds"

    id: Mapped[int] = mapped_column(primary_key=True)
    stage_id: Mapped[int] = mapped_column(
        sa.ForeignKey("stages.id", ondelete="CASCADE"), nullable=False
    )
    round_no: Mapped[int] = mapped_column(sa.SmallInteger, nullable=False)
    name_ar: Mapped[str | None] = mapped_column(sa.String(80))
    name_en: Mapped[str | None] = mapped_column(sa.String(80))

    stage: Mapped["Stage"] = relationship(back_populates="round_names")

    __table_args__ = (
        sa.UniqueConstraint("stage_id", "round_no", name="uq_knockout_round"),
    )
