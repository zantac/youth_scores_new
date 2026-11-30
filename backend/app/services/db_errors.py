"""The admin endpoints' net for a database error no route handled."""

from __future__ import annotations

from flask import current_app, jsonify
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.extensions import db


def admin_db_error(exc: SQLAlchemyError):
    """Say what happened in words, and leave the session usable for the rest of the
    request. Logged, so it still reaches error tracking."""
    db.session.rollback()
    current_app.logger.exception("unhandled DB error in an admin endpoint")
    if isinstance(exc, IntegrityError):
        return jsonify({"error": "تعذّر الحفظ: بيانات مكررة أو مرتبطة ببيانات أخرى"}), 409
    return jsonify({"error": "تعذّر الحفظ: خطأ في قاعدة البيانات"}), 500
