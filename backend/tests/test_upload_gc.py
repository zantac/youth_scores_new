"""Replaced photos free their storage.

When a player photo is replaced (or rotated, which saves a new file) the old file
is deleted — but only if no row anywhere still names it. `flask cleanup-uploads`
sweeps files already left behind. See app/services/upload_gc.py.
"""

import os
import sys
import time
import uuid
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_tla3bny_organizer_player_photo import _png, _post_photo, _seed  # noqa: E402
from test_tla3bny_organizer_player_photo import client  # noqa: E402,F401 (fixture)


def _make_file(folder, sub="", age_hours=48):
    """Create a stored upload on disk and backdate it past the sweep's grace."""
    name = f"{uuid.uuid4().hex}.jpg"
    d = os.path.join(folder, sub) if sub else folder
    os.makedirs(d, exist_ok=True)
    fp = os.path.join(d, name)
    with open(fp, "wb") as fh:
        fh.write(b"x" * 10)
    old = time.time() - age_hours * 3600
    os.utime(fp, (old, old))
    return name, fp


@pytest.fixture()
def t3(client, tmp_path):  # noqa: F811
    app, db = client
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    s = _seed(db)
    from app.models import Tla3bnyPlayer
    name, fp = _make_file(str(tmp_path))
    db.session.get(Tla3bnyPlayer, s["player_id"]).photo_path = f"uploads/{name}"
    db.session.commit()
    return app, db, s, name, fp


# ── the reference check ──────────────────────────────────────────────────────

def test_upload_name_only_accepts_our_files():
    from app.services.upload_gc import upload_name
    h = "a" * 32
    assert upload_name(f"uploads/{h}.jpg") == f"{h}.jpg"
    assert upload_name(f"https://api.example.com/uploads/{h}.png") == f"{h}.png"
    assert upload_name(f"uploads/private/{h}.pdf") == f"{h}.pdf"
    # External links and hand-named files are never ours to delete.
    for v in (None, "", "old.jpg", "https://facebook.com/pic.jpg", f"uploads/{h}.svg"):
        assert upload_name(v) is None


# ── tla3bny: replace / rotate ───────────────────────────────────────────────

def test_organizer_replace_deletes_old_photo(t3):
    app, db, s, name, fp = t3
    assert _post_photo(app, s["player_id"], s["collab"]).status_code == 200
    assert not os.path.exists(fp)
    from app.models import Tla3bnyPlayer
    db.session.expire_all()
    new = db.session.get(Tla3bnyPlayer, s["player_id"]).photo_path
    assert os.path.exists(os.path.join(app.config["UPLOAD_FOLDER"], new.rsplit("/", 1)[-1]))


def test_old_photo_kept_while_another_row_uses_it(t3):
    app, db, s, name, fp = t3
    from app.models import Tla3bnyAcademy, Tla3bnyCompetition
    # A JSON column and a plain one, in other tables, in another URL form.
    ac = Tla3bnyAcademy.query.first()
    ac.photos = [f"https://cdn.example.com/uploads/{name}"]
    db.session.commit()
    assert _post_photo(app, s["player_id"], s["collab"]).status_code == 200
    assert os.path.exists(fp)

    ac.photos = []
    Tla3bnyCompetition.query.first().organizer_photo_path = f"uploads/{name}"
    db.session.commit()
    assert _post_photo(app, s["player_id"], s["collab"]).status_code == 200
    assert os.path.exists(fp)


def test_refused_replace_keeps_old_photo(t3):
    app, db, s, name, fp = t3
    assert _post_photo(app, s["player_id"], s["other"]).status_code == 403
    assert os.path.exists(fp)


def test_rotate_deletes_unrotated_original(t3):
    app, db, s, name, fp = t3
    from PIL import Image
    Image.open(_png()).save(fp, "JPEG")  # rotate reads the real bytes
    r = app.test_client().post(
        f"/api/tla3bny/players/{s['player_id']}/photo/rotate",
        json={"direction": "left"},
        headers={"Authorization": f"Bearer {s['collab']}"},
    )
    assert r.status_code == 200
    assert not os.path.exists(fp)


# ── youthscores: admin saves a new photo URL ────────────────────────────────

@pytest.fixture()
def ys(tmp_path):
    from test_admin_validation import _Site
    site = _Site()
    site.app.config["UPLOAD_FOLDER"] = str(tmp_path)
    name, fp = _make_file(str(tmp_path))
    with site.app.app_context():
        from app.extensions import db
        from app.models import Player
        db.session.get(Player, site.player).profile_pic_url = f"https://api.example.com/uploads/{name}"
        db.session.commit()
    return site, name, fp


def test_youthscores_new_photo_deletes_old(ys):
    site, name, fp = ys
    r = site.call("patch", f"/api/admin/player-teams/{site.reg}",
                  photo="https://api.example.com/uploads/" + "b" * 32 + ".jpg")
    assert r.status_code == 200
    assert not os.path.exists(fp)


def test_youthscores_other_edit_keeps_photo(ys):
    site, name, fp = ys
    assert site.call("patch", f"/api/admin/player-teams/{site.reg}", shirt_number=7).status_code == 200
    assert os.path.exists(fp)


def test_youthscores_shared_photo_kept(ys):
    site, name, fp = ys
    with site.app.app_context():
        from app.extensions import db
        from app.models import Club
        Club.query.first().logo_url = f"https://api.example.com/uploads/{name}"
        db.session.commit()
    site.call("patch", f"/api/admin/player-teams/{site.reg}", photo=None)
    assert os.path.exists(fp)


# ── the sweep ───────────────────────────────────────────────────────────────

def test_cleanup_uploads_sweep(t3):
    app, db, s, used, used_fp = t3
    folder = app.config["UPLOAD_FOLDER"]
    orphan, orphan_fp = _make_file(folder)
    private_orphan, private_fp = _make_file(folder, sub="private")
    fresh, fresh_fp = _make_file(folder, age_hours=1)  # uploaded, form not saved yet
    other_fp = os.path.join(folder, "keep-me.jpg")     # not one of our names
    open(other_fp, "wb").close()

    runner = app.test_cli_runner()
    dry = runner.invoke(args=["cleanup-uploads"])
    assert dry.exit_code == 0, dry.output
    assert "unused: 2 files" in dry.output
    assert os.path.exists(orphan_fp) and os.path.exists(private_fp)

    done = runner.invoke(args=["cleanup-uploads", "--commit"])
    assert done.exit_code == 0, done.output
    assert not os.path.exists(orphan_fp)
    assert not os.path.exists(private_fp)
    for fp in (used_fp, fresh_fp, other_fp):
        assert os.path.exists(fp)


def test_cleanup_refuses_when_nothing_is_referenced(t3):
    app, db, s, used, used_fp = t3
    from app.models import Tla3bnyPlayer
    db.session.get(Tla3bnyPlayer, s["player_id"]).photo_path = None
    db.session.commit()
    r = app.test_cli_runner().invoke(args=["cleanup-uploads", "--commit"])
    assert r.exit_code != 0
    assert "wrong database" in r.output
    assert os.path.exists(used_fp)


# ── coach photos and logos ──────────────────────────────────────────────────

def _put(app, path, tok, **files):
    # A fresh app context per request: current_user() caches on g, and the
    # fixture's open context would otherwise carry one login into the next.
    with app.app_context():
        return app.test_client().put(
            path, data={k: (_png(), "new.png") for k in files},
            content_type="multipart/form-data",
            headers={"Authorization": f"Bearer {tok}"},
        )


def test_tla3bny_coach_photo_and_logos_replace(client, tmp_path):  # noqa: F811
    app, db = client
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    s = _seed(db)
    from app.models import Tla3bnyAcademy, Tla3bnyCoach, Tla3bnyCompetition, Tla3bnyTeam
    ac = Tla3bnyAcademy.query.first()
    comp = Tla3bnyCompetition.query.filter_by(name="Cup").one()
    coach = Tla3bnyCoach(team_id=Tla3bnyTeam.query.first().id, name="C")
    db.session.add(coach)
    fps = {}
    for key, obj, attr in (("academy", ac, "logo_path"), ("comp", comp, "logo_path"),
                           ("coach", coach, "photo_path")):
        name, fps[key] = _make_file(str(tmp_path))
        setattr(obj, attr, f"uploads/{name}")
    db.session.commit()

    assert _put(app, "/api/tla3bny/academies/me", s["owner"], logo=1).status_code == 200
    assert _put(app, f"/api/tla3bny/competitions/{comp.id}", s["collab"], logo=1).status_code == 200
    assert _put(app, f"/api/tla3bny/coaches/{coach.id}", s["owner"], photo=1).status_code == 200
    for key, fp in fps.items():
        assert not os.path.exists(fp), key


def test_tla3bny_copied_competition_logo_kept(client, tmp_path):  # noqa: F811
    app, db = client
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    s = _seed(db)
    from app.models import Tla3bnyCompetition
    name, fp = _make_file(str(tmp_path))
    for c in Tla3bnyCompetition.query.all():  # a copy shares the source's logo
        c.logo_path = f"uploads/{name}"
    db.session.commit()
    comp = Tla3bnyCompetition.query.filter_by(name="Cup").one()
    assert _put(app, f"/api/tla3bny/competitions/{comp.id}", s["collab"], logo=1).status_code == 200
    assert os.path.exists(fp)


def test_tla3bny_coach_edit_without_photo_keeps_it(client, tmp_path):  # noqa: F811
    app, db = client
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    s = _seed(db)
    from app.models import Tla3bnyCoach, Tla3bnyTeam
    name, fp = _make_file(str(tmp_path))
    coach = Tla3bnyCoach(team_id=Tla3bnyTeam.query.first().id, name="C", photo_path=f"uploads/{name}")
    db.session.add(coach)
    db.session.commit()
    r = app.test_client().put(f"/api/tla3bny/coaches/{coach.id}", json={"name": "D"},
                              headers={"Authorization": f"Bearer {s['owner']}"})
    assert r.status_code == 200
    assert os.path.exists(fp)


def test_youthscores_club_logo_and_coach_photos(ys):
    site, _, _ = ys
    folder = site.app.config["UPLOAD_FOLDER"]
    url = "https://api.example.com/uploads/"
    with site.app.app_context():
        from app.extensions import db
        from app.models import Club, ClubStaff, Coach, Team, TeamCoach
        team = db.session.get(Team, site.ctx["home_id"])
        files = {k: _make_file(folder) for k in ("logo", "staff", "tc")}
        club = db.session.get(Club, team.club_id)
        club.logo_url = url + files["logo"][0]
        c1 = Coach(full_name_ar="مدرب", profile_pic_url=url + files["staff"][0])
        c2 = Coach(full_name_ar="مدرب ٢", profile_pic_url=url + files["tc"][0])
        db.session.add_all([c1, c2])
        db.session.flush()
        st = ClubStaff(club_id=club.id, coach_id=c1.id)
        tc = TeamCoach(team_id=team.id, coach_id=c2.id, start_date=date(2026, 8, 1))
        db.session.add_all([st, tc])
        db.session.commit()
        ids = dict(club=club.id, st=st.id, tc=tc.id)

    # A non-photo edit keeps every file.
    assert site.call("patch", f"/api/admin/clubs/{ids['club']}", city_ar="القاهرة").status_code == 200
    assert site.call("patch", f"/api/admin/club-staff/{ids['st']}", role_ar="مدير").status_code == 200
    assert all(os.path.exists(fp) for _, fp in files.values())

    new = url + "c" * 32 + ".jpg"
    assert site.call("patch", f"/api/admin/clubs/{ids['club']}", logo_url=new).status_code == 200
    assert site.call("patch", f"/api/admin/club-staff/{ids['st']}", photo=new).status_code == 200
    assert site.call("patch", f"/api/admin/team-coaches/{ids['tc']}", photo=new).status_code == 200
    for key, (_, fp) in files.items():
        assert not os.path.exists(fp), key


# ── team photos and news images ─────────────────────────────────────────────

def _req(app, method, path, tok, **body):
    with app.app_context():  # fresh g per request, see _put
        return getattr(app.test_client(), method)(
            path, json=body, headers={"Authorization": f"Bearer {tok}"})


def test_tla3bny_team_photo_replace(client, tmp_path):  # noqa: F811
    app, db = client
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    s = _seed(db)
    from app.models import Tla3bnyTeam
    name, fp = _make_file(str(tmp_path))
    team = Tla3bnyTeam.query.first()
    team.photo_path = f"uploads/{name}"
    db.session.commit()
    assert _req(app, "put", f"/api/tla3bny/teams/{team.id}", s["owner"], name="X").status_code == 200
    assert os.path.exists(fp)
    new = "uploads/" + "d" * 32 + ".jpg"
    assert _req(app, "put", f"/api/tla3bny/teams/{team.id}", s["owner"], photo_path=new).status_code == 200
    assert not os.path.exists(fp)


def test_tla3bny_news_gallery_edit_and_delete(client, tmp_path):  # noqa: F811
    app, db = client
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    s = _seed(db)
    from app.models import Tla3bnyCompetition, Tla3bnyNews, Tla3bnyPlayer
    comp = Tla3bnyCompetition.query.filter_by(name="Cup").one()
    (a, fa), (b, fb), (c, fc) = (_make_file(str(tmp_path)) for _ in range(3))
    paths = [f"uploads/{a}", f"uploads/{b}", f"uploads/{c}"]
    # Award news reuses a player's photo: deleting the news must keep it.
    db.session.get(Tla3bnyPlayer, s["player_id"]).photo_path = paths[2]
    n = Tla3bnyNews(competition_id=comp.id, title="T", images=paths, image_path=paths[0])
    db.session.add(n)
    db.session.commit()

    # Edit that doesn't touch images keeps them all.
    assert _req(app, "put", f"/api/tla3bny/news/{n.id}", s["collab"], body="x").status_code == 200
    assert all(os.path.exists(f) for f in (fa, fb, fc))
    # Dropping the cover deletes only it.
    assert _req(app, "put", f"/api/tla3bny/news/{n.id}", s["collab"],
                images=paths[1:]).status_code == 200
    assert not os.path.exists(fa) and os.path.exists(fb)
    # Deleting the news deletes its own images, not the player's photo.
    assert _req(app, "delete", f"/api/tla3bny/news/{n.id}", s["collab"]).status_code == 200
    assert not os.path.exists(fb)
    assert os.path.exists(fc)


def test_youthscores_news_gallery_edit_and_delete(ys):
    site, _, _ = ys
    folder = site.app.config["UPLOAD_FOLDER"]
    url = "https://api.example.com/uploads/"
    (a, fa), (b, fb) = _make_file(folder), _make_file(folder)
    r = site.call("post", "/api/admin/news", title_ar="خبر", date="2026-11-30",
                  is_published=False, images=[url + a, url + b])
    assert r.status_code == 201, r.get_json()
    nid = r.get_json()["id"]

    assert site.call("patch", f"/api/admin/news/{nid}", title_ar="خبر ٢").status_code == 200
    assert os.path.exists(fa) and os.path.exists(fb)
    assert site.call("patch", f"/api/admin/news/{nid}", images=[url + b]).status_code == 200
    assert not os.path.exists(fa) and os.path.exists(fb)
    assert site.call("delete", f"/api/admin/news/{nid}").status_code == 200
    assert not os.path.exists(fb)
