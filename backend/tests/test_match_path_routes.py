"""Path-route entity pages: Flask serves the per-entity sentinel shell (static
export can't prebuild every id) and 301s the legacy /<entity>?id= form to it. OG
injection with real data is covered by the frontend pilot + manual checks; here we
pin the routing (no DB row -> the plain shell is served) for each migrated entity."""

import os
import tempfile

import pytest

os.environ.setdefault("FLASK_ENV", "development")

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db

# Entities that have a /<entity>/<id> path route + sentinel shell.
ENTITIES = ["match", "club", "competition", "team", "player", "coach", "venue"]

SHELL = "<html><head><title>{e} | Youth Scores</title></head><body>{e} shell</body></html>"


def _app():
    fe = tempfile.mkdtemp()
    for e in ENTITIES:
        os.makedirs(os.path.join(fe, e, "_"), exist_ok=True)
        with open(os.path.join(fe, e, "_", "index.html"), "w", encoding="utf-8") as f:
            f.write(SHELL.format(e=e))
    with open(os.path.join(fe, "index.html"), "w", encoding="utf-8") as f:
        f.write("<html><head><title>home</title></head><body>home</body></html>")
    tmpdb = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmpdb.close()
    # The URI is read while the app is built, so it has to be in place beforehand —
    # setting it afterwards leaves the tests reading the local dev database.
    orig = DevelopmentConfig.SQLALCHEMY_DATABASE_URI
    DevelopmentConfig.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmpdb.name}"
    try:
        app = create_app("development")
    finally:
        DevelopmentConfig.SQLALCHEMY_DATABASE_URI = orig
    app.config["FRONTEND_DIR"] = fe
    with app.app_context():
        db.create_all()
    return app


@pytest.mark.parametrize("entity", ENTITIES)
def test_legacy_query_form_301s_to_path(entity):
    r = _app().test_client().get(f"/{entity}?id=5")
    assert r.status_code == 301
    assert r.headers["Location"].rstrip("/").endswith(f"/{entity}/5")


@pytest.mark.parametrize("entity", ENTITIES)
def test_non_numeric_id_does_not_redirect(entity):
    r = _app().test_client().get(f"/{entity}?id=abc")
    assert r.status_code != 301


@pytest.mark.parametrize("entity", ENTITIES)
def test_missing_row_serves_the_shell_as_404(entity):
    r = _app().test_client().get(f"/{entity}/5/")
    assert r.status_code == 404
    assert b"shell" in r.data  # no DB row -> plain sentinel shell


@pytest.mark.parametrize("entity", ENTITIES)
def test_path_form_without_trailing_slash(entity):
    r = _app().test_client().get(f"/{entity}/5")
    assert r.status_code == 404
    assert b"shell" in r.data


@pytest.mark.parametrize("entity", ENTITIES)
def test_legacy_query_form_with_slash_301s_too(entity):
    r = _app().test_client().get(f"/{entity}/?id=5&tab=x")
    assert r.status_code == 301
    assert r.headers["Location"].endswith(f"/{entity}/5/?tab=x")


def test_huge_id_is_a_404_not_an_error():
    assert _app().test_client().get("/player/" + "9" * 30 + "/").status_code == 404


def _seed(app):
    from datetime import date

    from app.models import AgeGroup, Club, Player, PlayerTeam, Team, Venue

    with app.app_context():
        ag = AgeGroup(name_ar="٢٠٠٥", name_en="2005", oldest_birth_year=2005)
        club = Club(name_ar="سموحة", city_ar="الإسكندرية")
        p = Player(full_name_ar="محمود", birth_year=2005)
        v = Venue(name_ar="استاد")
        db.session.add_all([ag, club, p, v])
        db.session.flush()
        team = Team(club_id=club.id, age_group_id=ag.id)
        db.session.add(team)
        db.session.flush()
        db.session.add(PlayerTeam(player_id=p.id, team_id=team.id, start_date=date(2025, 1, 1)))
        db.session.commit()
        return {"player": p.id, "club": club.id, "team": team.id, "venue": v.id}


def test_existing_rows_are_200_with_canonical_and_real_description():
    app = _app()
    for e in ENTITIES:
        path = os.path.join(app.config["FRONTEND_DIR"], e, "_", "index.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write('<html><head><title>x</title><meta name="description" content="g"/></head></html>')
    ids = _seed(app)
    c = app.test_client()
    html = {}
    for e, i in ids.items():
        r = c.get(f"/{e}/{i}/?tab=1", base_url="https://www.youthscores.org")
        assert r.status_code == 200, e
        html[e] = r.get_data(as_text=True)
        assert f'<link rel="canonical" href="https://www.youthscores.org/{e}/{i}/"/>' in html[e]
    assert "محمود · مواليد 2005 · سموحة" in html["player"]
    assert "سموحة · الإسكندرية · فرق الناشئين (1)" in html["club"]
    assert "سموحة - ٢٠٠٥ · اللاعبون" in html["team"]
    # Social cards keep their own wording: a club's has no description at all.
    assert "og:description" not in html["club"]


def test_failed_preview_of_an_existing_row_is_not_a_404(monkeypatch):
    import app as app_pkg

    app = _app()
    ids = _seed(app)
    monkeypatch.setattr(app_pkg, "_render_share_page", lambda *a, **k: None)
    assert app.test_client().get(f"/player/{ids['player']}/").status_code == 200


def test_static_pages_have_a_query_free_canonical():
    app = _app()
    fe = app.config["FRONTEND_DIR"]
    for page in ("news", "clubs", "more"):
        os.makedirs(os.path.join(fe, page))
        with open(os.path.join(fe, page, "index.html"), "w", encoding="utf-8") as f:
            f.write("<html><head><title>x</title></head></html>")
    c = app.test_client()
    b = "https://www.youthscores.org"

    def get(path):
        return c.get(path, base_url=b).get_data(as_text=True)

    assert f'rel="canonical" href="{b}/"' in get("/?x=1")
    assert f'rel="canonical" href="{b}/clubs/"' in get("/clubs")
    assert f'rel="canonical" href="{b}/news/"' in get("/news/")
    assert 'rel="canonical"' not in get("/more/")  # not in the sitemap
    assert 'rel="canonical"' not in get("/news/?id=5")  # an article, not the list
