"""Public visitors may compare shared vehicles and own private temporary vehicles."""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from simco2.api.app import create_app
from test_api import energy, vehicle
from test_discovery_and_resolved_routing import FakeGeocoder, FakeRouter


def _app(tmp_path):
    app = create_app(tmp_path / "visitor-vehicles.sqlite",
                     geocoder=FakeGeocoder(), routing_provider=FakeRouter())
    app.state.db.create_user("admin", "long-private-admin-password")
    admin = TestClient(app)
    login = admin.post("/auth/login", json={
        "username": "admin", "password": "long-private-admin-password"})
    assert login.status_code == 200
    admin.headers["Authorization"] = "Bearer " + login.json()["access_token"]
    shared_energy = admin.post("/energies", json=energy())
    assert shared_energy.status_code == 201
    shared = admin.post("/vehicles", json=vehicle())
    assert shared.status_code == 201
    return app, admin, shared.json()


def test_public_can_compare_admin_and_own_vehicle_but_not_others(tmp_path):
    app, admin, shared = _app(tmp_path)
    a, b = TestClient(app), TestClient(app)
    assert a.post("/public/session").status_code == 200
    assert b.post("/public/session").status_code == 200
    assert [v["id"] for v in a.get("/vehicles").json()] == [shared["id"]]
    data = {**vehicle(), "label": "Autocar privé A", "source": "Fiche utilisateur A"}
    created = a.post("/public/vehicles", json=data)
    assert created.status_code == 201, created.text
    private = created.json()
    assert private["scope"] == "temporary"
    assert {v["id"] for v in a.get("/vehicles").json()} == {shared["id"], private["id"]}
    assert [v["id"] for v in b.get("/vehicles").json()] == [shared["id"]]
    assert b.get("/vehicles/versions/" + private["id"]).status_code == 404
    assert admin.get("/vehicles/versions/" + private["id"]).status_code == 404
    assert admin.post("/public/vehicles", json=data).status_code == 403
    assert a.post("/vehicles", json=data).status_code == 403

    quote_a = a.post("/routing/resolve", json={
        "origin": "Caen", "destination": "Rouen"})
    assert quote_a.status_code == 200, quote_a.text
    fields = {
        "name": "Comparaison publique",
        "route_quote_id": quote_a.json()["quote_id"],
        "vehicle_version_ids": [shared["id"], private["id"]],
        "start_date": "2026-11-30", "passengers": 40,
        "max_vehicles": 2, "day_plan": False
    }
    comparison = a.post("/comparisons", json=fields)
    assert comparison.status_code == 201, comparison.text
    assert len(comparison.json()["entries"]) == 2
    assert b.get("/comparisons/" + comparison.json()["id"]).status_code == 404
    quote_b = b.post("/routing/resolve", json={
        "origin": "Caen", "destination": "Rouen"})
    assert quote_b.status_code == 200
    unavailable = b.post("/comparisons", json={
        **fields, "route_quote_id": quote_b.json()["quote_id"]})
    assert unavailable.status_code == 404

    # An idle session loses its private versions and calculations, not shared data.
    guest_id = a.get("/auth/me").json()["id"]
    with app.state.db.session() as con:
        con.execute("UPDATE session_tokens SET expires_at=? WHERE user_id=?",
                    ((datetime.now(timezone.utc) - timedelta(seconds=2)).isoformat(),
                     guest_id))
    assert a.get("/auth/me").status_code == 401
    assert app.state.db.cleanup_expired_guests() == 1
    assert b.get("/vehicles").json()[0]["id"] == shared["id"]
    assert admin.get("/vehicles").json()[0]["id"] == shared["id"]
    assert app.state.db.get_vehicle(shared["id"])["payload"]["label"] == shared["payload"]["label"]
    assert b.get("/vehicles/versions/" + private["id"]).status_code == 404


def test_idle_expiry_renews_on_activity_but_not_passage_of_time(tmp_path):
    app, _, _ = _app(tmp_path)
    c = TestClient(app)
    first = c.post("/public/session")
    assert first.status_code == 200
    ident = c.get("/auth/me").json()["id"]
    assert first.json()["session_id"] == ident
    with app.state.db.session() as con:
        con.execute("UPDATE users SET created_at=? WHERE id=?",
                    ((datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(), ident))
        con.execute("UPDATE session_tokens SET expires_at=? WHERE user_id=?",
                    ((datetime.now(timezone.utc) + timedelta(seconds=5)).isoformat(), ident))
    # Original creation was hours ago, but the visitor is still active.
    renewed = c.post("/public/session")
    assert renewed.status_code == 200
    assert renewed.json()["expires_in_seconds"] == 1200
    assert renewed.json()["session_id"] == ident
    assert c.get("/auth/me").json()["id"] == ident
    with app.state.db.session() as con:
        con.execute("UPDATE session_tokens SET expires_at=? WHERE user_id=?",
                    ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), ident))
    assert c.get("/auth/me").status_code == 401
    second = c.post("/public/session")
    assert second.status_code == 200
    assert second.json()["session_id"] != ident
    assert c.get("/auth/me").json()["id"] != ident


def test_guest_vehicle_limit_and_validation(tmp_path):
    app, _, _ = _app(tmp_path)
    c = TestClient(app)
    assert c.post("/public/session").status_code == 200
    for i in range(12):
        result = c.post("/public/vehicles", json={
            **vehicle(), "label": f"Véhicule temporaire {i}"})
        assert result.status_code == 201, result.text
    last = c.post("/public/vehicles", json={
        **vehicle(), "label": "Autocar numéro 13"})
    assert last.status_code == 422, last.text
    bad = c.post("/public/vehicles", json={
        **vehicle(), "unit": "kg"})
    assert bad.status_code == 422
