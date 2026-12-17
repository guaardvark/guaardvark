""""Train LoRA" on an untrainable base names the field that holds it (#583).

A member's own "Train base" field wins over Settings → Media models → Cast train
base. When that field holds a base that cannot be trained yet (FLUX.1 Dev), the
message used to send the user to Settings, which may already hold a trainable
base, so following it changed nothing.
"""
import pytest

try:
    from flask import Flask
    from backend.models import Subject, db
    from backend.api.cast_library_api import bp as cast_library_bp
    from backend.services import media_model_registry as mmr
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)


def test_trainable_bases_are_the_ready_ones():
    names = mmr.trainable_base_names()
    assert mmr.get_profile(mmr.ZIMAGE_TURBO)["name"] in names
    assert mmr.get_profile(mmr.FLUX_DEV)["name"] not in names


def test_member_field_message_names_the_member_field():
    with pytest.raises(ValueError) as e:
        mmr.assert_train_ready(mmr.FLUX_DEV, from_member=True)
    msg = str(e.value)
    assert "not ready" in msg
    assert "Train base (Training Data tab)" in msg
    assert "Settings → Media models" not in msg
    assert mmr.get_profile(mmr.ZIMAGE_TURBO)["name"] in msg


def test_settings_message_still_points_to_settings():
    with pytest.raises(ValueError) as e:
        mmr.assert_train_ready(mmr.FLUX_DEV)
    msg = str(e.value)
    assert "Settings → Media models → Cast train base" in msg
    assert mmr.get_profile(mmr.ZIMAGE_TURBO)["name"] in msg
    assert "Training Data tab" not in msg


@pytest.fixture
def client(tmp_path):
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                       "STORAGE_DIR": str(tmp_path)})
    db.init_app(app)
    app.register_blueprint(cast_library_bp)
    with app.app_context():
        db.create_all()
        s = Subject(name="Sage Harlow", kind="character", trigger_word="sage_harlow",
                    training_settings_json={"base_model_id": mmr.FLUX_DEV})
        db.session.add(s)
        db.session.commit()
        app.config["SUBJECT_ID"] = s.id
        yield app.test_client()
        db.session.remove()
        db.drop_all()


def test_train_route_names_the_member_field(client, monkeypatch):
    # Settings already holds a trainable base; the member's field does not.
    monkeypatch.setattr(mmr, "get_cast_train_base_setting", lambda: mmr.ZIMAGE_TURBO)
    sid = client.application.config["SUBJECT_ID"]
    prefix = cast_library_bp.url_prefix or ""
    r = client.post(f"{prefix}/subjects/{sid}/train", json={})
    assert r.status_code == 400
    body = r.get_json()
    assert body["error"] == "train_base_not_ready"
    assert "Train base (Training Data tab)" in body["message"]
    assert "Settings → Media models" not in body["message"]


def test_member_message_offers_only_what_the_member_field_lists():
    with pytest.raises(ValueError) as e:
        mmr.assert_train_ready(mmr.FLUX_DEV, from_member=True)
    offered = set(mmr.trainable_base_names(mmr.MEMBER_TRAIN_BASE_CHOICES))
    others = set(mmr.trainable_base_names()) - offered
    assert offered and all(f"'{n}'" in str(e.value) for n in offered)
    assert not any(f"'{n}'" in str(e.value) for n in others)
