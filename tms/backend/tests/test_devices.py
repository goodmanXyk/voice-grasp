"""设备管理测试。"""


def test_create_and_heartbeat(client, admin_headers, seeded_data):
    device = seeded_data["device"]
    resp = client.post(
        f"/api/v1/devices/{device['id']}/heartbeat", headers=admin_headers
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "online"
    assert resp.json()["last_seen_at"] is not None


def test_operator_cannot_create_device(client, operator_headers, seeded_data):
    resp = client.post(
        "/api/v1/devices",
        json={
            "site_id": seeded_data["site"]["id"],
            "name": "X",
            "code": "X-1",
        },
        headers=operator_headers,
    )
    assert resp.status_code == 403


def test_disable_device(client, admin_headers, seeded_data):
    device = seeded_data["device"]
    resp = client.patch(
        f"/api/v1/devices/{device['id']}",
        json={"is_enabled": False},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["is_enabled"] is False
    assert resp.json()["status"] == "disabled"


def test_delete_device_blocked_with_active_task(
    client, admin_headers, seeded_data
):
    task = client.post(
        "/api/v1/tasks",
        json={
            "template_id": seeded_data["template"]["id"],
            "device_id": seeded_data["device"]["id"],
        },
        headers=admin_headers,
    ).json()
    client.post(f"/api/v1/tasks/{task['id']}/start", headers=admin_headers)

    resp = client.delete(
        f"/api/v1/devices/{seeded_data['device']['id']}", headers=admin_headers
    )
    assert resp.status_code == 409