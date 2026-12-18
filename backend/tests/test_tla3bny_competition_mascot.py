"""The competition mascot (تميمة البطولة): the organizer uploads it with an
optional name, it is public on the competition, and removing or replacing it
frees the old file."""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_tla3bny_organizer_player_photo import _png, _seed  # noqa: E402
from test_tla3bny_organizer_player_photo import client  # noqa: E402,F401 (fixture)


def _put(app, cid, tok, data):
    return app.test_client().put(
        f"/api/tla3bny/competitions/{cid}", data=data,
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {tok}"},
    )


def _comp_id():
    from app.models import Tla3bnyCompetition
    return Tla3bnyCompetition.query.filter_by(name="Cup").one().id


def _stored(app, path):
    return os.path.exists(os.path.join(app.config["UPLOAD_FOLDER"], path.rsplit("/", 1)[-1]))


def test_upload_name_public_and_remove(client, tmp_path):  # noqa: F811
    app, db = client
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    s = _seed(db)
    cid = _comp_id()

    r = _put(app, cid, s["collab"], {"name": "Cup", "mascot_name": "Blaze",
                                    "mascot": (_png(), "m.png")})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["mascot_name"] == "Blaze"
    first = body["mascot_path"]
    assert first and _stored(app, first)

    # Public: anyone reading the competition sees it.
    pub = app.test_client().get(f"/api/tla3bny/competitions/{cid}").get_json()
    assert pub["mascot_path"] == first and pub["mascot_name"] == "Blaze"

    # A save that doesn't mention the mascot leaves it alone.
    r = _put(app, cid, s["collab"], {"name": "Cup", "location": "Cairo"})
    assert r.get_json()["mascot_path"] == first

    # Replacing it frees the old file.
    r = _put(app, cid, s["collab"], {"name": "Cup", "mascot": (_png(), "m2.png")})
    second = r.get_json()["mascot_path"]
    assert second != first and _stored(app, second) and not _stored(app, first)

    # An empty mascot_path removes it, and frees the file.
    r = _put(app, cid, s["collab"], {"name": "Cup", "mascot_path": "", "mascot_name": ""})
    assert r.get_json()["mascot_path"] is None
    assert not r.get_json()["mascot_name"]
    assert not _stored(app, second)


def test_other_organizer_cannot_set_mascot(client, tmp_path):  # noqa: F811
    app, db = client
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    s = _seed(db)
    r = _put(app, _comp_id(), s["other"], {"name": "Cup", "mascot": (_png(), "m.png")})
    assert r.status_code == 403
