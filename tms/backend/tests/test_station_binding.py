"""站点绑定任务模板测试：站点侧绑定自动生成模板步骤。"""


def test_create_template_without_steps(client, admin_headers, seeded_data):
    site = seeded_data["site"]
    resp = client.post(
        "/api/v1/templates",
        json={"site_id": site["id"], "name": "空模板", "code": "EMPTY-1", "template_type": "配送"},
        headers=admin_headers,
    )
    assert resp.status_code == 201
    assert resp.json()["step_count"] == 0


def test_bind_station_to_template(client, admin_headers, seeded_data):
    site = seeded_data["site"]
    # 先建一个无步骤模板
    tpl = client.post(
        "/api/v1/templates",
        json={"site_id": site["id"], "name": "配送模板", "code": "TPL-BIND", "template_type": "配送"},
        headers=admin_headers,
    ).json()

    # 新建站点并绑定模板
    resp = client.post(
        "/api/v1/stations",
        json={
            "site_id": site["id"], "name": "出餐口", "code": "OUT-B", "x": 1, "y": 2,
            "station_type": "work", "template_id": tpl["id"],
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201
    assert resp.json()["template_id"] == tpl["id"]
    assert resp.json()["template_name"] == "配送模板"
    assert resp.json()["template_seq"] == 0

    # 模板详情应包含该站点步骤
    detail = client.get(f"/api/v1/templates/{tpl['id']}", headers=admin_headers).json()
    assert detail["step_count"] == 1
    assert detail["steps"][0]["station_code"] == "OUT-B"

    # 再绑定第二个站点，序号自动追加
    resp2 = client.post(
        "/api/v1/stations",
        json={"site_id": site["id"], "name": "工位", "code": "DESK-B", "x": 3, "y": 4,
              "station_type": "work", "template_id": tpl["id"]},
        headers=admin_headers,
    )
    assert resp2.status_code == 201
    assert resp2.json()["template_seq"] == 1

    # 解绑第一个站点 -> 模板步骤减少
    client.patch(
        f"/api/v1/stations/{resp.json()['id']}",
        json={"template_id": None},
        headers=admin_headers,
    )
    detail2 = client.get(f"/api/v1/templates/{tpl['id']}", headers=admin_headers).json()
    assert detail2["step_count"] == 1
    assert detail2["steps"][0]["station_code"] == "DESK-B"



def test_create_task_without_target_ok(client, admin_headers, seeded_data):
    """无目标放置点也可建任务（机器人按自身流程执行，如巡检）。"""
    tpl = seeded_data["template"]
    resp = client.post(
        "/api/v1/tasks",
        json={"template_id": tpl["id"], "device_id": seeded_data["device"]["id"]},
        headers=admin_headers,
    )
    assert resp.status_code == 201
    assert resp.json()["target_station_code"] is None


def test_task_target_station_ok(client, admin_headers, seeded_data):
    """目标放置点必须属于模板点位集合；绑定后建任务成功并回填。"""
    site = seeded_data["site"]
    # 建一个模板
    tpl = client.post(
        "/api/v1/templates",
        json={"site_id": site["id"], "name": "配送模板", "code": "TPL-TGT"},
        headers=admin_headers,
    ).json()
    # 建站点并绑定到模板（加入点位集合）
    st = client.post(
        "/api/v1/stations",
        json={"site_id": site["id"], "name": "工位1", "code": "DESK-1", "x": 1, "y": 2,
              "station_type": "work", "template_id": tpl["id"]},
        headers=admin_headers,
    ).json()

    # 模板点位集合接口
    sts = client.get(f"/api/v1/templates/{tpl['id']}/stations", headers=admin_headers)
    assert sts.status_code == 200
    assert [x["code"] for x in sts.json()] == ["DESK-1"]

    resp = client.post(
        "/api/v1/tasks",
        json={
            "template_id": tpl["id"],
            "device_id": seeded_data["device"]["id"],
            "target_station_code": "DESK-1",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201, resp.text
    task = resp.json()
    assert task["target_station_code"] == "DESK-1"
    assert task["target_station_name"] == "工位1"


def test_task_target_station_not_in_template(client, admin_headers, seeded_data):
    """目标放置点未绑定到该模板 -> 拒绝。"""
    site = seeded_data["site"]
    tpl = client.post(
        "/api/v1/templates",
        json={"site_id": site["id"], "name": "模板A", "code": "TPL-A"},
        headers=admin_headers,
    ).json()
    # 站点未绑定模板
    st = client.post(
        "/api/v1/stations",
        json={"site_id": site["id"], "name": "工位X", "code": "DESK-X", "x": 1, "y": 2,
              "station_type": "work"},
        headers=admin_headers,
    ).json()
    resp = client.post(
        "/api/v1/tasks",
        json={
            "template_id": tpl["id"],
            "device_id": seeded_data["device"]["id"],
            "target_station_code": "DESK-X",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 422
    assert "点位集合" in resp.json()["message"]


def test_task_target_station_unknown(client, admin_headers, seeded_data):
    resp = client.post(
        "/api/v1/tasks",
        json={
            "template_id": seeded_data["template"]["id"],
            "device_id": seeded_data["device"]["id"],
            "target_station_code": "NO-SUCH",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 404


def test_create_task_with_initial_status(client, admin_headers, seeded_data):
    """自定义初始状态：直接创建为待领取(queued)。"""
    resp = client.post(
        "/api/v1/tasks",
        json={
            "template_id": seeded_data["template"]["id"],
            "device_id": seeded_data["device"]["id"],
            "name": "直接待领取",
            "status": "pending",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["status"] == "pending"

def test_create_task_by_codes(client, admin_headers, seeded_data):
    """模板编号 + 设备编号 创建任务（无需 UUID）。"""
    tpl = seeded_data["template"]
    dev = seeded_data["device"]
    resp = client.post(
        "/api/v1/tasks",
        json={"template_code": tpl["code"], "device_codes": [dev["code"]], "name": "按编号创建", "status": "pending"},
        headers=admin_headers,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["device_name"] == dev["name"]

    # 未知模板编号 -> 404
    resp2 = client.post(
        "/api/v1/tasks",
        json={"template_code": "NO-TPL", "device_codes": [dev["code"]]},
        headers=admin_headers,
    )
    assert resp2.status_code == 404