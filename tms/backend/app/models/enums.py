"""业务枚举定义。"""

import enum


class UserRole(str, enum.Enum):
    """用户角色。"""

    ADMIN = "admin"          # 管理员: 全部权限
    OPERATOR = "operator"    # 操作员: 查看 + 任务操作


class SiteStatus(str, enum.Enum):
    """场地状态。"""

    ACTIVE = "active"
    SUSPENDED = "suspended"


class DeviceStatus(str, enum.Enum):
    """设备在线状态。"""

    ONLINE = "online"
    OFFLINE = "offline"
    DISABLED = "disabled"


class StationTrigger(str, enum.Enum):
    """站点触发类型。"""

    NO_TRIGGER = "no_trigger"   # 不触发
    TRIGGER = "trigger"         # 触发
    BLOCK = "block"             # 阻塞


class StationType(str, enum.Enum):
    """站点类型。"""

    WORK = "work"               # 作业点
    SAFE = "safe"               # 安全点
    TEMP_PICKUP = "temp_pickup" # 临时取货点
    FRIDGE_SAFE = "fridge_safe" # 冰箱安全点
    PICK_FRAME = "pick_frame"   # 取框点
    PUT_FRAME = "put_frame"     # 放框点


class TemplateStepAction(str, enum.Enum):
    """模板步骤动作（保留兼容；任务子任务统一使用 EXECUTE）。"""

    NAVIGATE = "navigate"
    WAIT = "wait"
    CHARGE = "charge"
    PATROL = "patrol"
    EXECUTE = "execute"         # 执行阶段（设备按自身程序执行）


class TaskStatus(str, enum.Enum):
    """任务状态机: pending(待领取) -> claimed(已领取) -> running(正在执行) -> completed(完成) / failed(失败) / cancelled(取消)。"""

    PENDING = "pending"        # 待领取：设备可轮询领取
    CLAIMED = "claimed"        # 已领取：设备已接受任务
    RUNNING = "running"        # 正在执行：设备开始工作
    COMPLETED = "completed"    # 完成
    FAILED = "failed"          # 失败
    CANCELLED = "cancelled"    # 取消


class SubTaskStatus(str, enum.Enum):
    """子任务状态（每个子任务 = 一台设备的一个执行阶段）。"""

    PENDING = "pending"        # 待领取
    CLAIMED = "claimed"        # 已领取
    RUNNING = "running"        # 正在执行
    COMPLETED = "completed"    # 完成
    FAILED = "failed"          # 失败
    SKIPPED = "skipped"        # 跳过


class TaskPriority(int, enum.Enum):
    """任务优先级。"""

    LOW = 1
    NORMAL = 5
    HIGH = 8
    URGENT = 10


class TaskCaller(str, enum.Enum):
    """任务呼叫者来源。"""

    MANUAL = "manual"
    API = "api"
    SYSTEM = "system"


__all__ = [
    "UserRole",
    "SiteStatus",
    "DeviceStatus",
    "StationTrigger",
    "StationType",
    "TemplateStepAction",
    "TaskStatus",
    "SubTaskStatus",
    "TaskPriority",
    "TaskCaller",
]