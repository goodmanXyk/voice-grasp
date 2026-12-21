"""Validated intent mapping and user-facing virtual task decomposition."""

from __future__ import annotations

from typing import Any

ALLOWED_INTENTS = {
    "CREATE_SORT_TASK",
    "CONTROL_GRIPPER_CLOSE",
    "CONTROL_GRIPPER_OPEN",
    "QUERY_TASK_STATUS",
    "QUERY_TASK_PROGRESS",
    "QUERY_TRAY_STATUS",
    "QUERY_TMS_STATS",
    "QUERY_TMS_TASK_DETAILS",
    "QUERY_TMS_DEVICES",
    "QUERY_ARM_POSE",
    "QUERY_ARM_DIAGNOSTICS",
    "QUERY_GRIPPER",
    "QUERY_SYSTEM_STATUS",
    "QUERY_GPU_STATUS",
    "QUERY_CAMERA_STATUS",
    "QUERY_CALIBRATION",
    "CONTROL_ARM_POINT",
    "RETRY_TASK",
    "HELP",
}


def map_text_to_intent(text: str) -> dict[str, Any]:
    normalized = str(text).strip()
    if any(word in normalized for word in ("重试", "再来一次", "重新执行", "再试一下")):
        return {"intent": "RETRY_TASK", "arguments": {}, "reply": "我重新安排这一轮任务。"}
    if any(word in normalized for word in ("关闭夹爪", "夹爪关闭", "闭合夹爪", "把夹爪关上", "关上夹爪")):
        return {"intent": "CONTROL_GRIPPER_CLOSE", "arguments": {"position": 0}, "reply": "我来执行夹爪闭合。"}
    if any(word in normalized for word in ("打开夹爪", "夹爪打开", "张开夹爪", "把夹爪打开", "打开抓手")):
        return {"intent": "CONTROL_GRIPPER_OPEN", "arguments": {"position": 100}, "reply": "我来执行夹爪打开。"}
    if any(word in normalized for word in ("托盘拍照位", "托盘观察位", "去托盘位")):
        return {"intent": "CONTROL_ARM_POINT", "arguments": {"point": "tray_photo"}, "reply": "我来让机械臂前往托盘拍照位。"}
    if any(word in normalized for word in ("抓取拍照位", "抓取观察位", "回初始位", "回到初始位", "回原点")):
        return {"intent": "CONTROL_ARM_POINT", "arguments": {"point": "pick_photo"}, "reply": "我来让机械臂回到抓取观察位。"}
    if any(word in normalized for word in ("夹爪", "爪子", "开合", "抓手")):
        return {"intent": "QUERY_GRIPPER", "arguments": {}, "reply": "我来读取夹爪当前状态。"}
    # “机械臂当前状态/机器人现在状态” describes the arm controller, not
    # the Worker scheduler.  Keep this before the broad task-status fallback.
    if (any(word in normalized for word in ("温度", "电压", "力矩", "加速度", "急停原因", "故障原因", "物理数据", "诊断", "具体参数")) and any(word in normalized for word in ("机械臂", "机器人", "设备", "关节"))) or any(word in normalized for word in ("机械臂状态", "机械臂当前状态", "机械臂现在状态", "机械臂实时状态", "机器人状态", "机器人当前状态", "机器人实时状态")) or (("机械臂" in normalized or "机器人" in normalized) and "状态" in normalized):
        return {"intent": "QUERY_ARM_DIAGNOSTICS", "arguments": {}, "reply": "我来读取机械臂的实时诊断数据。"}
    if any(word in normalized for word in ("姿态", "位姿", "TCP", "tcp", "坐标", "关节角", "机械臂位置", "机械臂当前的位置", "机械臂现在的位置", "机械臂当前位置", "机械臂在哪", "机械臂到哪了", "现在机械臂在哪")):
        return {"intent": "QUERY_ARM_POSE", "arguments": {}, "reply": "我来读取机械臂当前位姿。"}
    if any(word in normalized for word in ("显存", "GPU", "gpu", "显卡内存")):
        return {"intent": "QUERY_GPU_STATUS", "arguments": {}, "reply": "我来查看显卡显存占用。"}
    if any(word in normalized for word in ("内存", "CPU", "cpu", "处理器", "系统占用", "占用率", "资源")):
        return {"intent": "QUERY_SYSTEM_STATUS", "arguments": {}, "reply": "我来查看本机资源占用。"}
    if any(word in normalized for word in ("相机", "摄像头", "画面", "帧率", "相机在线", "相机状态")):
        return {"intent": "QUERY_CAMERA_STATUS", "arguments": {}, "reply": "我来查看相机服务状态。"}
    if any(word in normalized for word in ("手眼", "标定矩阵", "标定结果")):
        return {"intent": "QUERY_CALIBRATION", "arguments": {}, "reply": "我来读取当前生效的手眼标定矩阵。"}
    # Questions about which robots/devices are online belong to TMS 的设备管理,
    # not to the task statistics page.  Keep this before the broad 状态/任务
    # matching below so “现在在线的机器人是谁” is routed correctly.
    if any(word in normalized for word in (
        "在线的机器人", "哪些机器人在线", "在线机器人", "机器人在线",
        "在线设备", "哪些设备在线", "设备在线", "设备列表", "设备管理",
        "有哪些设备", "有什么设备",
    )):
        return {"intent": "QUERY_TMS_DEVICES", "arguments": {}, "reply": "我来查看 TMS 设备管理中的在线设备。"}
    if any(word in normalized for word in ("任务编号", "任务号", "开始时间", "结束时间", "任务详情", "哪一笔任务")):
        return {"intent": "QUERY_TMS_TASK_DETAILS", "arguments": {}, "reply": "我来读取 TMS 任务的编号和完整时间信息。"}
    if any(word in normalized for word in ("总数", "几个成功", "几个失败", "任务统计", "有多少个任务", "多少个整理", "成功有几个", "失败有几个", "当前有哪些任务", "正在执行的任务")):
        return {"intent": "QUERY_TMS_STATS", "arguments": {}, "reply": "我来读取 TMS 的任务统计。"}
    if any(word in normalized for word in ("托盘穴位", "穴位情况", "穴位状态", "哪些穴位空", "空穴位", "占用穴位", "托盘里有没有", "托盘状态")):
        return {"intent": "QUERY_TRAY_STATUS", "arguments": {}, "reply": "我来核对最近一次托盘 ArUco 标记识别结果。"}
    if any(word in normalized for word in ("整理", "收拾", "抓取", "放到托盘", "清理桌面", "桌面上的物体", "桌面东西")):
        return {"intent": "CREATE_SORT_TASK", "arguments": {"quantity": "all", "workpiece_type": "block"}, "reply": "好的，我开始整理桌面工件。"}
    if any(word in normalized for word in ("进度", "执行到哪", "进行到哪", "抓取到第几个", "当前步骤", "完成了吗")):
        return {"intent": "QUERY_TASK_PROGRESS", "arguments": {}, "reply": "我来把当前任务的执行阶段和计数核对清楚。"}
    if any(word in normalized for word in ("状态",)):
        return {"intent": "QUERY_TASK_STATUS", "arguments": {}, "reply": "我来查询当前任务状态。"}
    return {"intent": "HELP", "arguments": {}, "reply": "你可以直接告诉我想聊什么，或者让我整理桌面、查询设备状态。"}


def validate_intent(payload: dict[str, Any]) -> dict[str, Any]:
    intent = str(payload.get("intent") or "")
    if intent not in ALLOWED_INTENTS:
        raise ValueError(f"不允许的 Agent 意图: {intent}")
    return payload


def virtual_queue() -> list[dict[str, Any]]:
    """Display-only view of the current single-arm tray workflow."""
    names = [
        ("PRECHECK", "先了解当前工作区和设备反馈"),
        ("PICK_OBSERVE", "从最新画面看看桌面现在是什么情况"),
        ("OBJECT_DETECTING", "结合视觉结果判断下一步怎么做"),
        ("GRASPING", "靠近目标并确认抓取反馈"),
        ("TRAY_OBSERVE", "核对托盘当前可用的放置位置"),
        ("PLACING", "按识别到的位置完成摆放"),
        ("PLACE_VERIFY", "确认物体确实落在合适的位置"),
        ("WAIT_TRAY_SPACE", "穴位已满，等待释放后继续"),
        ("LOOP_OR_FINISH", "根据新的画面决定继续还是结束"),
    ]
    return [{"seq": index, "node": node, "label": label, "physical_subtask": False} for index, (node, label) in enumerate(names)]
