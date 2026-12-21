"""任务模板测试。"""


def test_template_detail_has_steps(client, admin_headers, seeded_data):
    tpl = seeded_data["template"]
    resp = client.get(f"/api/v1/templates/{tpl['id']}", headers=admin_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["step_count"] == 2
    assert data["steps"][0]["station_code"] == "A1"
    assert data["steps"][0]["station_name"] == "拣选点A"


def test_template_step_wrong_site_rejected(client, admin_headers, seeded_data):
    other_site = client.post(
        "/api/v1/sites",
        json={"name": "其他场地", "code": "OTHER-1"},
        headers=admin_headers,
    ).json()
    resp = client.post(
        "/api/v1/templates",
        json={
            "site_id": other_site["id"],
            "name": "坏模板",
            "code": "BAD-1",
            "steps": [{"station_id": seeded_data["st1"]["id"], "action": "navigate"}],
        },
        headers=admin_headers,
    )
    assert resp.status_code == 422


def test_update_template_steps(client, admin_headers, seeded_data):
    tpl = seeded_data["template"]
    resp = client.patch(
        f"/api/v1/templates/{tpl['id']}",
        json={
            "name": "改名模板",
            "steps": [{"station_id": seeded_data["st2"]["id"], "action": "navigate"}],
        },
        headers=admin_headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "改名模板"
    assert len(data["steps"]) == 1
    assert data["steps"][0]["station_code"] == "B1"


def test_delete_template_blocked_with_tasks(client, admin_headers, seeded_data):
    client.post(
        "/api/v1/tasks",
        json={
            "template_id": seeded_data["template"]["id"],
            "device_id": seeded_data["device"]["id"],
        },
        headers=admin_headers,
    )
    resp = client.delete(
        f"/api/v1/templates/{seeded_data['template']['id']}", headers=admin_headers
    )
    assert resp.status_code == 409


def test_operator_cannot_create_template(client, operator_headers, seeded_data):
    resp = client.post(
        "/api/v1/templates",
        json={
            "site_id": seeded_data["site"]["id"],
            "name": "X",
            "code": "X-1",
        },
        headers=operator_headers,
    )
    assert resp.status_code == 403