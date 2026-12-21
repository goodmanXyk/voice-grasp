import os

import requests

BASE_URL = "http://192.168.10.243:8100/api/v1"

LOGIN_URL = BASE_URL + "/auth/login"
CREATE_TASK_URL = BASE_URL + "/tasks"
TASK_URL = BASE_URL + "/tasks"
PENDING_URL = BASE_URL + "/tasks/pending"


def headers(token):
    return {"Authorization": "Bearer " + token, "Content-Type": "application/json"}


def login():
    """登录，返回 access_token"""
    username = os.environ.get("TMS_USERNAME", "admin")
    password = os.environ.get("TMS_PASSWORD")
    if not password:
        raise RuntimeError("请先在环境变量 TMS_PASSWORD 中设置本地管理员密码")
    response = requests.post(LOGIN_URL, json={"username": username, "password": password})
    if response.status_code == 200:
        print("\nLOGIN SUCCESSFUL")
        access_token = response.json()["access_token"]
        print(access_token)
        return access_token
    else:
        print("LOGIN FAILED:", response.status_code, response.text)
        return None


def create_task(token, template_code="CF-001", device_codes=None, name="咖啡速递", status="pending"):
    """创建任务：只创建「待领取」任务，不改任何状态。按短编号创建，无需 UUID"""
    if device_codes is None:
        device_codes = ["Coffee-01", "Lumi-01"]
    body = {
        "template_code": template_code,
        "device_codes": device_codes,
        "name": name,
        "status": status,
    }
    response = requests.post(CREATE_TASK_URL, headers=headers(token), json=body)
    if response.status_code == 201:
        task = response.json()
        print("\nCREATE TASK SUCCESSFUL")
        print("任务ID:", task["id"])
        print("任务编号:", task["task_no"])
        print("任务名称:", task["name"])
        print("状态:", task["status"])
        for st in task["subtasks"]:
            print("  阶段%d: %s | %s" % (st["seq"] + 1, st.get("device_name") or st.get("device_id"), st["status"]))
        return task
    else:
        print("CREATE TASK FAILED:", response.status_code, response.text)
        return None


def get_tasks(token, status=None):
    """获取任务列表，可按状态过滤: pending/claimed/running/completed/failed/cancelled"""
    url = TASK_URL + "?page=1&page_size=20"
    if status:
        url += "&status=" + status
    response = requests.get(url, headers=headers(token))
    if response.status_code == 200:
        data = response.json()
        print("\nTASK LIST (total=%d)" % data["total"])
        for t in data["items"]:
            print("  %s | %s | %s" % (t["task_no"], t["name"], t["status"]))
        return data["items"]
    else:
        print("GET TASKS FAILED:", response.status_code, response.text)
        return []


def get_task(token, task_id):
    """获取任务当前状态（详情）"""
    response = requests.get(TASK_URL + "/" + task_id, headers=headers(token))
    if response.status_code == 200:
        task = response.json()
        print("\nTASK DETAIL")
        print("  任务编号:", task["task_no"])
        print("  任务名称:", task["name"])
        print("  状态:", task["status"])
        for st in task["subtasks"]:
            print("  阶段%d: %s | %s" % (st["seq"] + 1, st.get("device_name") or st.get("device_id"), st["status"]))
        return task
    else:
        print("GET TASK FAILED:", response.status_code, response.text)
        return None


def get_pending(token, device_code):
    """设备轮询待领取任务（只查不改）"""
    response = requests.get(PENDING_URL + "?device_id=" + device_code, headers=headers(token))
    if response.status_code == 200:
        data = response.json()
        print("\nPENDING TASKS (total=%d)" % data["total"])
        for t in data["items"]:
            print("  %s | %s | %s" % (t["task_no"], t["name"], t["status"]))
        return data["items"]
    else:
        print("GET PENDING FAILED:", response.status_code, response.text)
        return []


# ===== 以下状态更新函数，仅在你需要时手动调用，脚本不会自动执行 =====

def claim(token, task_id, seq=0):
    """领取子任务（待领取 -> 已领取）"""
    return _update_subtask(token, task_id, seq, "claim")


def start(token, task_id, seq=0):
    """开始执行（已领取 -> 正在执行）"""
    return _update_subtask(token, task_id, seq, "start")


def complete(token, task_id, seq=0):
    """完成子任务"""
    return _update_subtask(token, task_id, seq, "complete")


def fail(token, task_id, seq=0, message="设备执行失败"):
    """上报失败"""
    url = TASK_URL + "/" + task_id + "/subtasks/" + str(seq) + "/fail?message=" + requests.utils.quote(message)
    response = requests.post(url, headers=headers(token))
    if response.status_code == 200:
        print("\nFAIL SUCCESSFUL -> 任务状态:", response.json()["status"])
    else:
        print("FAIL FAILED:", response.status_code, response.text)


def _update_subtask(token, task_id, seq, action):
    url = TASK_URL + "/" + task_id + "/subtasks/" + str(seq) + "/" + action
    response = requests.post(url, headers=headers(token))
    if response.status_code == 200:
        task = response.json()
        print("\n%s SUCCESSFUL -> 任务状态: %s" % (action.upper(), task["status"]))
        return task
    else:
        print("%s FAILED:" % action.upper(), response.status_code, response.text)
        return None


if __name__ == "__main__":
    token = login()
    if not token:
        exit(1)

    # 直接按固定 JSON 创建任务（不自动获取模板/设备）
    task = create_task(token)
    if task:
        print("\n任务已创建，状态: 待领取 | 任务ID:", task["id"])
