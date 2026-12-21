"""站点管理测试。"""


def test_create_station(client, admin_headers, seeded_data):
    site_id = seeded_data["site"]["id"]
    resp = client.post(
        "/api/v1/stations",
        json={
            "site_id": site_id,
            "name": "充电点",
            "code": "CHARGE-1",
            "x": 0.0,
            "y": 0.0,
            "r": 0.0,
            "station_type": "safe",
            "trigger_type": "trigger",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201
    assert resp.json()["trigger_type"] == "trigger"


def test_operator_cannot_create_station(client, operator_headers, seeded_data):
    resp = client.post(
        "/api/v1/stations",
        json={
            "site_id": seeded_data["site"]["id"],
            "name": "X",
            "code": "X-1",
            "x": 0,
            "y": 0,
        },
        headers=operator_headers,
    )
    assert resp.status_code == 403


def test_delete_station_blocked_when_referenced(client, admin_headers, seeded_data):
    resp = client.delete(
        f"/api/v1/stations/{seeded_data['st1']['id']}", headers=admin_headers
    )
    assert resp.status_code == 409


def test_station_filter_by_type(client, admin_headers, seeded_data):
    page = client.get(
        "/api/v1/stations",
        params={"station_type": "work"},
        headers=admin_headers,
    ).json()
    assert page["total"] == 2