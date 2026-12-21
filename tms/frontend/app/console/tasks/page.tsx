"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import { Modal } from "@/components/ui/Modal";
import { Badge, type Tone } from "@/components/ui/Badge";
import { EmptyState } from "@/components/ui/EmptyState";
import { Pagination } from "@/components/ui/Pagination";
import { Spinner } from "@/components/ui/Spinner";
import { useToast } from "@/components/ui/Toast";
import { http } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useTMSUpdates } from "@/lib/ws";
import { fmtDateTime } from "@/lib/format";
import {
  CALLER_LABEL,
  PRIORITY_LABEL,
  STEP_ACTION_LABEL,
  SUBTASK_STATUS_LABEL,
  TASK_STATUS_LABEL,
  TASK_STATUS_TONE,
  type Device,
  type Page,
  type Site,
  type SubTask,
  type Task,
  type TaskDetail,
  type Template,
} from "@/lib/types";

const STATUS_OPTIONS = [
  { value: "pending", label: "待领取" },
  { value: "claimed", label: "已领取" },
  { value: "running", label: "正在执行" },
  { value: "completed", label: "完成" },
  { value: "failed", label: "失败" },
  { value: "cancelled", label: "取消" },
];



export default function TasksPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const { show } = useToast();

  const [data, setData] = useState<Page<Task> | null>(null);
  const [sites, setSites] = useState<Site[]>([]);
  const [devices, setDevices] = useState<Device[]>([]);
  const [templates, setTemplates] = useState<Template[]>([]);

  const [keyword, setKeyword] = useState("");
  const [siteId, setSiteId] = useState("");
  const [deviceId, setDeviceId] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);

  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [createForm, setCreateForm] = useState({
    template_id: "",
    name: "",
    device_ids: [""],
    status: "pending",
  });

  const [detail, setDetail] = useState<TaskDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await http.get<Page<Task>>("/api/v1/tasks", {
        keyword: keyword || undefined,
        site_id: siteId || undefined,
        device_id: deviceId || undefined,
        status: status || undefined,
        page,
        page_size: 10,
      });
      setData(res);
    } catch (e) {
      show(e instanceof Error ? e.message : "加载失败", "error");
    } finally {
      setLoading(false);
    }
  }, [keyword, siteId, deviceId, status, page, show]);

  const loadOptions = useCallback(async () => {
    try {
      const [s, d, t] = await Promise.all([
        http.get<Page<Site>>("/api/v1/sites", { page: 1, page_size: 100 }),
        http.get<Page<Device>>("/api/v1/devices", { page: 1, page_size: 100, is_enabled: true }),
        http.get<Page<Template>>("/api/v1/templates", { page: 1, page_size: 100, is_enabled: true }),
      ]);
      setSites(s.items);
      setDevices(d.items);
      setTemplates(t.items);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // WebSocket updates are the fast path. A lightweight polling fallback
  // keeps API-created tasks visible if the exhibition LAN drops the socket.
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, 3000);
    return () => window.clearInterval(timer);
  }, [load]);

  useEffect(() => {
    void loadOptions();
  }, [loadOptions]);

  useTMSUpdates((message) => {
    if (message.event === "task_created" && page !== 1) {
      setPage(1);
      return;
    }
    void load();
    if (detail) void openDetail(detail.id);
  });

  const selectedTemplate = useMemo(
    () => templates.find((t) => t.id === createForm.template_id),
    [templates, createForm.template_id],
  );
  const templateDevices = useMemo(
    () => (selectedTemplate ? devices.filter((d) => d.site_id === selectedTemplate.site_id) : []),
    [devices, selectedTemplate],
  );

  function openCreate() {
    setCreateForm({ template_id: "", name: "", device_ids: [""], status: "created" });
    setCreateOpen(true);
  }

  function updateDevice(i: number, v: string) {
    setCreateForm((f) => {
      const device_ids = [...f.device_ids];
      device_ids[i] = v;
      return { ...f, device_ids };
    });
  }

  function removeDevice(i: number) {
    setCreateForm((f) => ({ ...f, device_ids: f.device_ids.filter((_, idx) => idx !== i) }));
  }

  function addDevice() {
    setCreateForm((f) => ({ ...f, device_ids: [...f.device_ids, ""] }));
  }

  async function handleCreate() {
    if (!createForm.template_id) {
      show("请选择任务模板", "error");
      return;
    }
    if (!createForm.name.trim()) {
      show("请填写任务名称", "error");
      return;
    }
    const device_ids = createForm.device_ids.filter((x) => x);
    if (device_ids.length === 0) {
      show("请至少选择一台执行设备", "error");
      return;
    }
    setCreating(true);
    try {
      const res = await http.post<TaskDetail>("/api/v1/tasks", {
        template_id: createForm.template_id,
        subtask_device_ids: device_ids,
        name: createForm.name.trim(),
        status: createForm.status,
        caller: "manual",
      });
      setCreateOpen(false);
      show("任务已创建，可启动执行");
      await load();
      setDetail(res);
    } catch (e) {
      show(e instanceof Error ? e.message : "创建失败", "error");
    } finally {
      setCreating(false);
    }
  }

  async function openDetail(id: string) {
    setDetailLoading(true);
    try {
      const d = await http.get<TaskDetail>(`/api/v1/tasks/${id}`);
      setDetail(d);
    } catch (e) {
      show(e instanceof Error ? e.message : "加载失败", "error");
    } finally {
      setDetailLoading(false);
    }
  }

  async function act(id: string, action: "start" | "cancel" | "retry") {
    try {
      const d = await http.post<TaskDetail>(`/api/v1/tasks/${id}/${action}`);
      setDetail(d);
      show(
        action === "start" ? "任务已排队，等待执行" :
        action === "cancel" ? "任务已取消" : "任务已重新排队",
      );
      await load();
    } catch (e) {
      show(e instanceof Error ? e.message : "操作失败", "error");
    }
  }

  async function handleDelete(t: Task) {
    if (!window.confirm(`确认删除任务「${t.name}」？`)) return;
    try {
      await http.delete(`/api/v1/tasks/${t.id}`);
      setDetail(null);
      show("任务已删除");
      await load();
    } catch (e) {
      show(e instanceof Error ? e.message : "删除失败", "error");
    }
  }

  function subtaskTone(st: SubTask): Tone {
    switch (st.status) {
      case "completed": return "green";
      case "running": return "blue";
      case "failed": return "red";
      case "skipped": return "gray";
      default: return "neutral";
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
          <Input
            placeholder="搜索名称 / 编号 / UUID"
            value={keyword}
            onChange={(e) => { setKeyword(e.target.value); setPage(1); }}
            className="h-9 w-44"
          />
          <Select
            value={siteId}
            onChange={(v) => { setSiteId(v); setPage(1); }}
            placeholder="全部场地"
            options={sites.map((s) => ({ value: s.id, label: s.name }))}
            className="w-28"
          />
          <Select
            value={deviceId}
            onChange={(v) => { setDeviceId(v); setPage(1); }}
            placeholder="全部设备"
            options={devices.map((d) => ({ value: d.id, label: d.name }))}
            className="w-28"
          />
          <Select
            value={status}
            onChange={(v) => { setStatus(v); setPage(1); }}
            placeholder="全部状态"
            options={STATUS_OPTIONS}
            className="w-28"
          />
          <Button variant="secondary" shape="rounded" size="sm" className="h-9" onClick={load}>查询</Button>
          <Button size="sm" className="h-9" onClick={openCreate}>+ 新建任务</Button>
      </div>

      <Card className="overflow-hidden">
        {loading && !data ? (
          <div className="flex justify-center py-20"><Spinner className="h-6 w-6 text-[#7cb8ff]" /></div>
        ) : data && data?.items?.length === 0 ? (
          <EmptyState title="暂无任务" description="选择模板与设备，创建并启动任务" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[1000px] text-sm">
              <thead>
                <tr className="border-b border-line text-left text-xs text-muted/60">
                  <th className="px-5 py-3 font-medium">任务编号</th>
                  <th className="px-5 py-3 font-medium">任务名称</th>
                  <th className="px-5 py-3 font-medium">场地 / 设备</th>
                  <th className="px-5 py-3 font-medium">优先级</th>
                  <th className="px-5 py-3 font-medium">呼叫者</th>
                  <th className="px-5 py-3 font-medium">状态</th>
                  <th className="px-5 py-3 font-medium">创建时间</th>
                  <th className="px-5 py-3 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {data?.items?.map((t) => (
                  <tr key={t.id} className="border-b border-line last:border-0 hover:bg-white/[0.04]/60">
                    <td className="px-5 py-3 font-mono text-xs text-muted">{t.task_no}</td>
                    <td className="px-5 py-3 font-medium text-ink">{t.name}</td>
                    <td className="px-5 py-3 text-muted">
                      {t.site_name ?? "—"}<br />
                      <span className="text-xs text-muted/60">{t.device_name ?? "未分配"}</span>
                    </td>
                    <td className="px-5 py-3"><Badge tone="neutral">{PRIORITY_LABEL[t.priority] ?? t.priority}</Badge></td>
                    <td className="px-5 py-3 text-muted">{CALLER_LABEL[t.caller]}</td>
                    <td className="px-5 py-3">
                      <Badge tone={(TASK_STATUS_TONE[t.status] as Tone) ?? "neutral"}>{TASK_STATUS_LABEL[t.status]}</Badge>
                    </td>
                    <td className="px-5 py-3 text-xs text-muted/60">{fmtDateTime(t.created_at)}</td>
                    <td className="px-5 py-3 text-right whitespace-nowrap">
                      <button onClick={() => openDetail(t.id)} className="rounded-lg px-2 py-1 text-[13px] text-[#7cb8ff] hover:bg-[#0285ff]/15">详情</button>
                      {(t.status === "pending" || t.status === "claimed" || t.status === "running") && (
                        <button onClick={() => act(t.id, "cancel")} className="rounded-lg px-2 py-1 text-[13px] text-amber-300 hover:bg-amber-500/100/10">取消</button>
                      )}
                      {t.status === "failed" && (
                        <button onClick={() => act(t.id, "retry")} className="rounded-lg px-2 py-1 text-[13px] text-[#7cb8ff] hover:bg-[#0285ff]/15">重试</button>
                      )}
                      {isAdmin && (
                        <button onClick={() => handleDelete(t)} className="rounded-lg px-2 py-1 text-[13px] text-red-400 hover:bg-red-500/100/10">删除</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data && <Pagination page={data.page} totalPages={data.total_pages} total={data.total} pageSize={data.page_size} onChange={setPage} />}
      </Card>

      {/* 新建任务 */}
      <Modal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="新建任务"
        subtitle="Create Task · 模板 + 执行设备（可多设备按顺序）"
        footer={
          <>
            <Button variant="secondary" onClick={() => setCreateOpen(false)}>取消</Button>
            <Button onClick={handleCreate} loading={creating}>创建任务</Button>
          </>
        }
      >
        <div className="space-y-4">
          <Input
            label="任务编号"
            value="保存后自动生成"
            disabled
            placeholder="自动生成"
          />
          <Input
            label="任务名称"
            value={createForm.name}
            onChange={(e) => setCreateForm((f) => ({ ...f, name: e.target.value }))}
            placeholder="如：咖啡订单-001"
          />
          <Select
            label="绑定任务模板"
            value={createForm.template_id}
            onChange={(v) => setCreateForm((f) => ({ ...f, template_id: v, device_ids: [""] }))}
            placeholder="请选择模板（区域）"
            options={templates.map((t) => ({ value: t.id, label: `${t.name}（${t.site_name ?? ""} · ${t.step_count} 个点位）` }))}
          />
          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <p className="text-sm font-medium text-ink">
                执行设备{createForm.device_ids.length > 1 ? `（${createForm.device_ids.length} 个阶段，按顺序执行）` : ""}
              </p>
              <Button size="sm" variant="secondary" onClick={addDevice} disabled={!createForm.template_id}>+ 添加设备</Button>
            </div>
            {!createForm.template_id ? (
              <p className="rounded-xl bg-white/[0.03] px-4 py-3 text-sm text-muted/70">请先选择任务模板</p>
            ) : (
              <div className="space-y-2">
                {createForm.device_ids.map((did, i) => (
                  <div key={i} className="flex items-center gap-2">
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-white/[0.08] text-xs font-semibold text-ink">{i + 1}</span>
                    <Select
                      value={did}
                      onChange={(v) => updateDevice(i, v)}
                      placeholder="选择该阶段设备"
                      options={templateDevices.map((d) => ({ value: d.id, label: `${d.name}（${d.code}）` }))}
                      className="flex-1"
                    />
                    <button onClick={() => removeDevice(i)} disabled={createForm.device_ids.length <= 1} className="rounded-lg p-1.5 text-muted hover:bg-white/5 hover:text-red-400 disabled:opacity-30" title="移除">✕</button>
                  </div>
                ))}
              </div>
            )}
          </div>
          <Select
            label="自定义任务状态"
            value={createForm.status}
            onChange={(v) => setCreateForm((f) => ({ ...f, status: v }))}
            options={[
              { value: "pending", label: "待领取" },
              { value: "claimed", label: "已领取" },
              { value: "running", label: "正在执行" },
              { value: "completed", label: "完成" },
              { value: "failed", label: "失败" },
            ]}
          />
        </div>
      </Modal>

      {/* 任务详情 */}
      <Modal
        open={!!detail}
        onClose={() => setDetail(null)}
        title={detail?.name ?? "任务详情"}
        subtitle={detail ? `${detail.task_no} · ${detail.site_name ?? ""}` : ""}
        width="max-w-2xl"
        footer={
          <>
            {(detail?.status === "pending" || detail?.status === "claimed" || detail?.status === "running") && (
              <Button variant="danger" onClick={() => act(detail.id, "cancel")}>取消任务</Button>
            )}
            {detail?.status === "failed" && (
              <Button variant="secondary" onClick={() => act(detail.id, "retry")}>重试任务</Button>
            )}
            {isAdmin && detail && detail.status !== "claimed" && detail.status !== "running" && (
              <Button variant="danger" onClick={() => handleDelete(detail)}>删除</Button>
            )}
            <Button variant="secondary" onClick={() => setDetail(null)}>关闭</Button>
          </>
        }
      >
        {detailLoading ? (
          <div className="flex justify-center py-12"><Spinner className="h-5 w-5 text-[#7cb8ff]" /></div>
        ) : detail ? (
          <div className="space-y-4">
            <div className="grid grid-cols-3 gap-3 text-sm">
              <div className="rounded-xl bg-surface px-4 py-3">
                <p className="text-xs text-muted/60">状态</p>
                <p className="mt-0.5"><Badge tone={(TASK_STATUS_TONE[detail.status] as Tone) ?? "neutral"}>{TASK_STATUS_LABEL[detail.status]}</Badge></p>
              </div>
              <div className="rounded-xl bg-surface px-4 py-3">
                <p className="text-xs text-muted/60">设备</p>
                <p className="mt-0.5 font-medium text-ink">{detail.device_name ?? "—"}</p>
              </div>
              <div className="rounded-xl bg-surface px-4 py-3">
                <p className="text-xs text-muted/60">模板</p>
                <p className="mt-0.5 font-medium text-ink">{detail.template_name ?? "—"}</p>
              </div>
              <div className="rounded-xl bg-surface px-4 py-3">
                <p className="text-xs text-muted/60">优先级 / 呼叫者</p>
                <p className="mt-0.5 font-medium text-ink">{PRIORITY_LABEL[detail.priority] ?? detail.priority} · {CALLER_LABEL[detail.caller]}</p>
              </div>
              <div className="rounded-xl bg-surface px-4 py-3">
                <p className="text-xs text-muted/60">开始时间</p>
                <p className="mt-0.5 text-[13px] text-ink">{fmtDateTime(detail.started_at)}</p>
              </div>
              <div className="rounded-xl bg-surface px-4 py-3">
                <p className="text-xs text-muted/60">结束时间</p>
                <p className="mt-0.5 text-[13px] text-ink">{fmtDateTime(detail.finished_at)}</p>
              </div>
            </div>

            {detail.error_message && (
              <div className="rounded-xl border border-red-500/25 bg-red-500/10 px-4 py-3 text-sm text-red-400">
                {detail.error_message}
              </div>
            )}

            <div>
              <p className="mb-2 text-[13px] font-medium text-ink">执行步骤</p>
              <ol className="space-y-2">
                {detail.subtasks.map((st) => (
                  <li key={st.id} className="rounded-xl border border-line bg-surface px-4 py-3">
                    <div className="flex items-center gap-3">
                      <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-[#0285ff]/15 text-xs font-semibold text-[#7cb8ff]-hover">{st.seq + 1}</span>
                      <span className="flex-1 font-medium text-ink">{st.station_name ?? st.station_code ?? STEP_ACTION_LABEL[st.action]}</span>
                      <Badge tone={subtaskTone(st)}>{SUBTASK_STATUS_LABEL[st.status]}</Badge>
                    </div>
                    <div className="mt-1.5 flex items-center gap-3 pl-9 text-xs text-muted/60">
                      <span>{STEP_ACTION_LABEL[st.action]}</span>
                      {st.station_code && <span className="font-mono">{st.station_code}</span>}
                      {st.target_x !== null && st.target_x !== undefined && (
                        <span className="font-mono">{st.target_x.toFixed(3)}, {st.target_y?.toFixed(3) ?? "-"}, {st.target_r?.toFixed(1) ?? "-"}</span>
                      )}
                      {st.error_message && <span className="text-red-400">{st.error_message}</span>}
                    </div>
                  </li>
                ))}
              </ol>
            </div>
          </div>
        ) : null}
      </Modal>
    </div>
  );
}
