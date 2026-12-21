"""场地管理测试。"""


def test_create_and_list_site(client, admin_headers):
    resp = client.post(
        "/api/v1/sites",
        json={"name": "测试场地", "code": "T-001", "manager": "李四"},
        headers=admin_headers,
    )
    assert resp.status_code == 201
    site = resp.json()
    assert site["code"] == "T-001"

    page = client.get("/api/v1/sites", headers=admin_headers).json()
    assert page["total"] == 1


def test_create_duplicate_code(client, admin_headers):
    client.post(
        "/api/v1/sites",
        json={"name": "A", "code": "DUP"},
        headers=admin_headers,
    )
    resp = client.post(
        "/api/v1/sites",
        json={"name": "B", "code": "DUP"},
        headers=admin_headers,
    )
    assert resp.status_code == 409


def test_operator_cannot_create_site(client, operator_headers):
    resp = client.post(
        "/api/v1/sites",
        json={"name": "X", "code": "X-1"},
        headers=operator_headers,
    )
    assert resp.status_code == 403


def test_update_site(client, admin_headers):
    site = client.post(
        "/api/v1/sites",
        json={"name": "A", "code": "U-1"},
        headers=admin_headers,
    ).json()
    resp = client.patch(
        f"/api/v1/sites/{site['id']}",
        json={"name": "A2", "status": "suspended"},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["name"] == "A2"
    assert resp.json()["status"] == "suspended"


def test_delete_site_blocked_with_resources(client, admin_headers, seeded_data):
    resp = client.delete(
        f"/api/v1/sites/{seeded_data['site']['id']}", headers=admin_headers
    )
    assert resp.status_code == 409


def test_delete_empty_site(client, admin_headers):
    site = client.post(
        "/api/v1/sites",
        json={"name": "A", "code": "D-1"},
        headers=admin_headers,
    ).json()
    resp = client.delete(f"/api/v1/sites/{site['id']}", headers=admin_headers)
    assert resp.status_code == 204