// 与后端 schema 对应的类型定义

export type UserRole = "admin" | "operator";
export type SiteStatus = "active" | "suspended";
export type DeviceStatus = "online" | "offline" | "disabled";
export type StationTrigger = "no_trigger" | "trigger" | "block";
export type StationType =
  | "work"
  | "safe"
  | "temp_pickup"
  | "fridge_safe"
  | "pick_frame"
  | "put_frame";
export type TemplateStepAction = "execute" | "navigate" | "wait" | "charge" | "patrol";
export type TaskStatus =
  | "pending"
  | "claimed"
  | "running"
  | "completed"
  | "failed"
  | "cancelled";
export type SubTaskStatus = "pending" | "claimed" | "running" | "completed" | "failed" | "skipped";
export type TaskCaller = "manual" | "api" | "system";

export interface User {
  id: string;
  username: string;
  display_name: string;
  role: UserRole;
  is_active: boolean;
  last_login_at: string | null;
  created_at: string;
}

export interface Site {
  id: string;
  name: string;
  code: string;
  address?: string | null;
  manager?: string | null;
  phone?: string | null;
  status: SiteStatus;
  remark?: string | null;
  created_at: string;
  updated_at: string;
}

export interface Device {
  id: string;
  site_id: string;
  site_name?: string | null;
  name: string;
  code: string;
  device_type: string;
  vendor?: string | null;
  model?: string | null;
  chassis_code?: string | null;
  vehicle_code?: string | null;
  ip?: string | null;
  mac?: string | null;
  is_enabled: boolean;
  status: DeviceStatus;
  last_seen_at?: string | null;
  description?: string | null;
  created_at: string;
  updated_at: string;
}

export interface Station {
  id: string;
  site_id: string;
  site_name?: string | null;
  name: string;
  code: string;
  x: number;
  y: number;
  r: number;
  variable_name?: string | null;
  slot_no?: string | null;
  trigger_type: StationTrigger;
  station_type: StationType;
  template_id?: string | null;
  template_name?: string | null;
  template_seq?: number | null;
  description?: string | null;
  created_at: string;
  updated_at: string;
}

export interface TemplateStep {
  id: string;
  seq: number;
  station_id?: string | null;
  station_code?: string | null;
  station_name?: string | null;
  action: TemplateStepAction;
  params: Record<string, unknown>;
}

export interface Template {
  id: string;
  site_id: string;
  site_name?: string | null;
  name: string;
  code: string;
  description?: string | null;
  template_type: string;
  is_enabled: boolean;
  step_count: number;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface TemplateDetail extends Template {
  steps: TemplateStep[];
}

export interface SubTask {
  id: string;
  seq: number;
  action: TemplateStepAction;
  station_id?: string | null;
  station_name?: string | null;
  station_code?: string | null;
  trigger_type?: string | null;
  target_x?: number | null;
  target_y?: number | null;
  target_r?: number | null;
  params: Record<string, unknown>;
  status: SubTaskStatus;
  error_message?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
}

export interface Task {
  id: string;
  task_no: string;
  site_id: string;
  site_name?: string | null;
  template_id?: string | null;
  template_name?: string | null;
  name: string;
  caller: TaskCaller;
  device_id?: string | null;
  device_name?: string | null;
  target_station_id?: string | null;
  target_station_name?: string | null;
  target_station_code?: string | null;
  priority: number;
  scheduled_at?: string | null;
  status: TaskStatus;
  error_message?: string | null;
  created_by?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface TaskDetail extends Task {
  subtasks: SubTask[];
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface Overview {
  device_total: number;
  device_online: number;
  device_offline: number;
  device_disabled: number;
  site_total: number;
  task_total: number;
  task_pending: number;
  task_claimed: number;
  task_running: number;
  task_today: number;
  task_completed_today: number;
  task_failed_today: number;
  task_cancelled_today: number;
}

// ---------- 字典 ----------

export const TASK_STATUS_LABEL: Record<TaskStatus, string> = {
  pending: "待领取",
  claimed: "已领取",
  running: "正在执行",
  completed: "完成",
  failed: "失败",
  cancelled: "取消",
};

export const TASK_STATUS_TONE: Record<TaskStatus, string> = {
  pending: "neutral",
  claimed: "amber",
  running: "blue",
  completed: "green",
  failed: "red",
  cancelled: "gray",
};

export const SUBTASK_STATUS_LABEL: Record<SubTaskStatus, string> = {
  pending: "待领取",
  claimed: "已领取",
  running: "正在执行",
  completed: "完成",
  failed: "失败",
  skipped: "已跳过",
};

export const DEVICE_STATUS_LABEL: Record<DeviceStatus, string> = {
  online: "在线",
  offline: "离线",
  disabled: "已禁用",
};

export const DEVICE_STATUS_TONE: Record<DeviceStatus, string> = {
  online: "green",
  offline: "gray",
  disabled: "neutral",
};

export const SITE_STATUS_LABEL: Record<SiteStatus, string> = {
  active: "启用",
  suspended: "停用",
};

export const STATION_TRIGGER_LABEL: Record<StationTrigger, string> = {
  no_trigger: "不触发",
  trigger: "触发",
  block: "阻塞",
};

export const STATION_TYPE_LABEL: Record<StationType, string> = {
  work: "作业点",
  safe: "安全点",
  temp_pickup: "临时取货点",
  fridge_safe: "冰箱安全点",
  pick_frame: "取框点",
  put_frame: "放框点",
};

export const STEP_ACTION_LABEL: Record<TemplateStepAction, string> = {
  execute: "执行",
  navigate: "导航",
  wait: "等待",
  charge: "充电",
  patrol: "巡检",
};

export const PRIORITY_LABEL: Record<number, string> = {
  1: "低",
  5: "普通",
  8: "高",
  10: "紧急",
};

export const CALLER_LABEL: Record<TaskCaller, string> = {
  manual: "手动",
  api: "API",
  system: "系统",
};