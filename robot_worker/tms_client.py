"""Small functional client for the TMS v1 device API.

The client deliberately mirrors the API shipped in TMS.zip.  It does not
cache task state locally: TMS remains the source of truth after a restart.
"""

from __future__ import annotations

import logging
import time
from typing import Any

try:
    import requests
except ImportError:  # simulation/tests can run with the Python standard library only
    requests = None  # type: ignore[assignment]

LOG = logging.getLogger(__name__)


def _requests():
    if requests is None:
        raise RuntimeError("TMS HTTP 客户端需要 requests；请在 Worker 环境安装 requests")
    return requests


def _api_url(config: dict[str, Any], path: str) -> str:
    base = str(config.get("base_url", "http://192.168.10.243:8100")).rstrip("/")
    if path.startswith("/api/"):
        return base + path
    return base + "/api/v1" + (path if path.startswith("/") else "/" + path)


def tms_login(config: dict[str, Any]) -> str:
    response = _requests().post(
        _api_url(config, "/auth/login"),
        json={"username": config["username"], "password": config["password"]},
        timeout=float(config.get("request_timeout_s", 8)),
    )
    response.raise_for_status()
    token = response.json().get("access_token")
    if not token:
        raise RuntimeError("TMS 登录响应缺少 access_token")
    config["token"] = str(token)
    return str(token)


def tms_request(
    config: dict[str, Any],
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    allow_status: tuple[int, ...] = (),
) -> Any:
    """Issue one request and transparently re-login once on 401."""
    token = config.get("token") or tms_login(config)
    headers = {"Authorization": f"Bearer {token}"}
    timeout = float(config.get("request_timeout_s", 8))
    response = _requests().request(
        method.upper(), _api_url(config, path), headers=headers,
        json=json_body, params=params, timeout=timeout,
    )
    if response.status_code == 401:
        tms_login(config)
        headers["Authorization"] = f"Bearer {config['token']}"
        response = _requests().request(
            method.upper(), _api_url(config, path), headers=headers,
            json=json_body, params=params, timeout=timeout,
        )
    if response.status_code in allow_status:
        return None if not response.content else response.json()
    response.raise_for_status()
    return None if not response.content else response.json()


def tms_heartbeat(config: dict[str, Any]) -> Any:
    return tms_request(config, "POST", f"/devices/{config['device_id']}/heartbeat")


def tms_pending(config: dict[str, Any]) -> list[dict[str, Any]]:
    payload = tms_request(
        config, "GET", "/tasks/pending", params={"device_id": config["device_id"]}
    ) or {}
    return list(payload.get("items", payload if isinstance(payload, list) else []))


def tms_running(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Return detailed RUNNING tasks assigned to this worker's device.

    A process restart must not orphan an already-running TMS subtask merely
    because the pending queue no longer contains it.  The list endpoint gives
    task summaries, so reload each match through the detail endpoint before
    the worker inspects its subtasks.
    """
    payload = tms_request(
        config,
        "GET",
        "/tasks",
        params={
            "device_id": config["device_id"],
            "status": "running",
            "page": 1,
            "page_size": 100,
        },
    ) or {}
    items = list(payload.get("items", payload if isinstance(payload, list) else []))
    return [tms_task(config, str(item["id"])) for item in items if item.get("id")]


def tms_task(config: dict[str, Any], task_id: str) -> dict[str, Any]:
    """Read one task's authoritative status from TMS.

    The worker normally receives tasks through ``/tasks/pending``.  A task
    that is already running has no pending subtask after a process restart,
    and a task cancelled from the TMS UI is likewise invisible to the local
    wait loop.  This small read keeps long in-task waits synchronized with
    the TMS source of truth.
    """
    return dict(tms_request(config, "GET", f"/tasks/{task_id}") or {})


def tms_claim(config: dict[str, Any], task_id: str, seq: int) -> Any:
    return tms_request(config, "POST", f"/tasks/{task_id}/subtasks/{int(seq)}/claim")


def tms_start(config: dict[str, Any], task_id: str, seq: int) -> Any:
    return tms_request(config, "POST", f"/tasks/{task_id}/subtasks/{int(seq)}/start")


def tms_complete(config: dict[str, Any], task_id: str, seq: int) -> Any:
    return tms_request(config, "POST", f"/tasks/{task_id}/subtasks/{int(seq)}/complete")


def tms_fail(config: dict[str, Any], task_id: str, seq: int, message: str) -> Any:
    return tms_request(
        config, "POST", f"/tasks/{task_id}/subtasks/{int(seq)}/fail",
        params={"message": message},
    )


def tms_retry(config: dict[str, Any], task_id: str) -> Any:
    """Reset a failed task to PENDING so the worker can reclaim it."""
    return tms_request(config, "POST", f"/tasks/{task_id}/retry")


def tms_update_node(
    config: dict[str, Any], task_id: str, node: str, *, details: dict[str, Any] | None = None
) -> bool:
    """Best-effort node event for newer TMS builds.

    The released TMS currently has no node/event endpoint. A 404/405 is
    intentionally ignored, while transport failures are logged and reported
    as false so the physical state machine can continue safely.
    """
    body = {"node": node, "worker_id": config.get("worker_id"), "details": details or {}}
    for path in (f"/tasks/{task_id}/nodes", f"/tasks/{task_id}/events"):
        try:
            tms_request(config, "POST", path, json_body=body, allow_status=(404, 405, 501))
            return True
        except Exception as exc:
            # Avoid importing requests in simulation-only environments; retain
            # the same best-effort semantics for HTTP 404/405/501.
            if getattr(getattr(exc, "response", None), "status_code", None) in (404, 405, 501):
                continue
            LOG.warning("TMS 节点上报失败: %s", exc)
            return False
    return False


def resolve_device_id(config: dict[str, Any]) -> str:
    """Resolve a configured device code once; IDs are preferred."""
    if config.get("device_id"):
        return str(config["device_id"])
    code = config.get("device_code")
    if not code:
        raise ValueError("需要配置 TMS_DEVICE_ID 或 TMS_DEVICE_CODE")
    payload = tms_request(config, "GET", "/devices", params={"page": 1, "page_size": 100}) or {}
    items = payload.get("items", [])
    match = next((item for item in items if str(item.get("code")) == str(code)), None)
    if not match or not match.get("id"):
        raise RuntimeError(f"TMS 中找不到设备编号: {code}")
    config["device_id"] = str(match["id"])
    return str(match["id"])
