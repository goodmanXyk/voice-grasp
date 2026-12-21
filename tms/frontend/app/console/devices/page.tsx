"use client";

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import { Modal } from "@/components/ui/Modal";
import { Badge } from "@/components/ui/Badge";
import { EmptyState } from "@/components/ui/EmptyState";
import { Pagination } from "@/components/ui/Pagination";
import { Spinner } from "@/components/ui/Spinner";
import { useToast } from "@/components/ui/Toast";
import { http } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { fmtDateTime, fmtRelative } from "@/lib/format";
import {
  DEVICE_STATUS_LABEL,
  DEVICE_STATUS_TONE,
  type Device,
  type Page,
  type Site,
} from "@/lib/types";

interface FormState {
  site_id: string;
  name: string;
  code: string;
  device_type: string;
  vendor: string;
  model: string;
  chassis_code: string;
  vehicle_code: string;
  ip: string;
  mac: string;
  is_enabled: boolean;
  description: string;
}

const emptyForm: FormState = {
  site_id: "",
  name: "",
  code: "",
  device_type: "chassis",
  vendor: "",
  model: "",
  chassis_code: "",
  vehicle_code: "",
  ip: "",
  mac: "",
  is_enabled: true,
  description: "",
};

export default function DevicesPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const { show } = useToast();

  const [data, setData] = useState<Page<Device> | null>(null);
  const [sites, setSites] = useState<Site[]>([]);
  const [keyword, setKeyword] = useState("");
  const [siteId, setSiteId] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<Device | null>(null);
  const [form, setForm] = useState<FormState>(emptyForm);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await http.get<Page<Device>>("/api/v1/devices", {
        keyword: keyword || undefined,
        site_id: siteId || undefined,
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
  }, [keyword, siteId, status, page, show]);

  const loadSites = useCallback(async () => {
    try {
      const res = await http.get<Page<Site>>("/api/v1/sites", { page: 1, page_size: 100 });
      setSites(res.items);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    void loadSites();
  }, [loadSites]);

  function openCreate() {
    setEditing(null);
    setForm({ ...emptyForm, site_id: siteId || sites[0]?.id || "" });
    setModalOpen(true);
  }

  function openEdit(d: Device) {
    setEditing(d);
    setForm({
      site_id: d.site_id,
      name: d.name,
      code: d.code,
      device_type: d.device_type,
      vendor: d.vendor ?? "",
      model: d.model ?? "",
      chassis_code: d.chassis_code ?? "",
      vehicle_code: d.vehicle_code ?? "",
      ip: d.ip ?? "",
      mac: d.mac ?? "",
      is_enabled: d.is_enabled,
      description: d.description ?? "",
    });
    setModalOpen(true);
  }

  async function handleSave() {
    if (!form.site_id || !form.name || !form.code) {
      show("请选择场地并填写名称、编号", "error");
      return;
    }
    setSaving(true);
    try {
      const body = {
        ...form,
        vendor: form.vendor || null,
        model: form.model || null,
        chassis_code: form.chassis_code || null,
        vehicle_code: form.vehicle_code || null,
        ip: form.ip || null,
        mac: form.mac || null,
        description: form.description || null,
      };
      if (editing) {
        await http.patch(`/api/v1/devices/${editing.id}`, body);
        show("设备已更新");
      } else {
        await http.post("/api/v1/devices", body);
        show("设备已创建");
      }
      setModalOpen(false);
      await load();
    } catch (e) {
      show(e instanceof Error ? e.message : "保存失败", "error");
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(d: Device) {
    if (!window.confirm(`确认删除设备「${d.name}」？存在排队/运行任务时无法删除。`)) return;
    try {
      await http.delete(`/api/v1/devices/${d.id}`);
      show("设备已删除");
      await load();
    } catch (e) {
      show(e instanceof Error ? e.message : "删除失败", "error");
    }
  }

  async function handleHeartbeat(d: Device) {
    try {
      await http.post(`/api/v1/devices/${d.id}/heartbeat`);
      show(`已向设备「${d.name}」上报心跳`);
      await load();
    } catch (e) {
      show(e instanceof Error ? e.message : "心跳上报失败", "error");
    }
  }

  const set = (k: keyof FormState) => (v: string | boolean) => setForm((f) => ({ ...f, [k]: v }));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
          <Input
            placeholder="搜索名称 / 编号 / IP"
            value={keyword}
            onChange={(e) => { setKeyword(e.target.value); setPage(1); }}
            className="h-9 w-48"
          />
          <Select
            value={siteId}
            onChange={(v) => { setSiteId(v); setPage(1); }}
            placeholder="全部场地"
            options={sites.map((s) => ({ value: s.id, label: s.name }))}
            className="w-28"
          />
          <Select
            value={status}
            onChange={(v) => { setStatus(v); setPage(1); }}
            placeholder="全部状态"
            options={[
              { value: "online", label: "在线" },
              { value: "offline", label: "离线" },
              { value: "disabled", label: "已禁用" },
            ]}
            className="w-28"
          />
          <Button variant="secondary" shape="rounded" size="sm" className="h-9" onClick={load}>查询</Button>
          {isAdmin && <Button size="sm" className="h-9" onClick={openCreate}>+ 新增设备</Button>}
      </div>

      <Card className="overflow-hidden">
        {loading && !data ? (
          <div className="flex justify-center py-20"><Spinner className="h-6 w-6 text-[#7cb8ff]" /></div>
        ) : data && data?.items?.length === 0 ? (
          <EmptyState title="暂无设备" description="新增设备后即可下发任务" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[1000px] text-sm">
              <thead>
                <tr className="border-b border-line text-left text-xs text-muted/60">
                  <th className="px-5 py-3 font-medium">设备</th>
                  <th className="px-5 py-3 font-medium">场地</th>
                  <th className="px-5 py-3 font-medium">类型</th>
                  <th className="px-5 py-3 font-medium">底盘/车辆</th>
                  <th className="px-5 py-3 font-medium">IP / MAC</th>
                  <th className="px-5 py-3 font-medium">状态</th>
                  <th className="px-5 py-3 font-medium">心跳</th>
                  <th className="px-5 py-3 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {data?.items?.map((d) => (
                  <tr key={d.id} className="border-b border-line last:border-0 hover:bg-white/[0.04]/60">
                    <td className="px-5 py-3">
                      <p className="font-medium text-ink">{d.name}</p>
                      <p className="font-mono text-xs text-muted/60">{d.code}</p>
                    </td>
                    <td className="px-5 py-3 text-muted">{d.site_name ?? "—"}</td>
                    <td className="px-5 py-3 text-muted">{d.device_type}{d.model ? ` · ${d.model}` : ""}</td>
                    <td className="px-5 py-3 text-muted">{d.chassis_code ?? "—"} / {d.vehicle_code ?? "—"}</td>
                    <td className="px-5 py-3 font-mono text-xs text-muted">{d.ip ?? "—"}<br />{d.mac ?? "—"}</td>
                    <td className="px-5 py-3">
                      <Badge tone={(DEVICE_STATUS_TONE[d.status] as "green" | "gray" | "neutral")}>
                        {DEVICE_STATUS_LABEL[d.status]}
                      </Badge>
                    </td>
                    <td className="px-5 py-3 text-xs text-muted/60">{fmtRelative(d.last_seen_at)}</td>
                    <td className="px-5 py-3 text-right whitespace-nowrap">
                      {isAdmin && (
                        <>
                          <button onClick={() => openEdit(d)} className="rounded-lg px-2 py-1 text-[13px] text-[#7cb8ff] hover:bg-[#0285ff]/15">编辑</button>
                          <button onClick={() => handleHeartbeat(d)} className="rounded-lg px-2 py-1 text-[13px] text-muted hover:bg-white/5" title="模拟设备心跳上报">心跳</button>
                          <button onClick={() => handleDelete(d)} className="rounded-lg px-2 py-1 text-[13px] text-red-400 hover:bg-red-500/100/10">删除</button>
                        </>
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

      <Modal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title={editing ? "编辑设备" : "新增设备"}
        subtitle={editing ? editing.code : "Device · 异构机器人/设备台账"}
        footer={
          <>
            <Button variant="secondary" onClick={() => setModalOpen(false)}>取消</Button>
            <Button onClick={handleSave} loading={saving}>保存</Button>
          </>
        }
      >
        <div className="grid grid-cols-2 gap-4">
          <Select label="所属场地" value={form.site_id} onChange={set("site_id")} placeholder="请选择场地" options={sites.map((s) => ({ value: s.id, label: s.name }))} />
          <Select label="设备类型" value={form.device_type} onChange={set("device_type")} options={[
            { value: "chassis", label: "移动底盘" },
            { value: "arm", label: "机械臂" },
            { value: "composite", label: "复合机器人" },
            { value: "other", label: "其他设备" },
          ]} />
          <Input label="设备名称" value={form.name} onChange={(e) => set("name")(e.target.value)} placeholder="如：机器人01" />
          <Input label="设备编号" value={form.code} disabled={!!editing} onChange={(e) => set("code")(e.target.value)} placeholder="如：ROB-01" />
          <Input label="厂商" value={form.vendor} onChange={(e) => set("vendor")(e.target.value)} placeholder="如：JAKA" />
          <Input label="型号" value={form.model} onChange={(e) => set("model")(e.target.value)} placeholder="如：JAKA Zu 5" />
          <Input label="底盘编号" value={form.chassis_code} onChange={(e) => set("chassis_code")(e.target.value)} placeholder="底盘编号" />
          <Input label="车辆编号" value={form.vehicle_code} onChange={(e) => set("vehicle_code")(e.target.value)} placeholder="车辆编号" />
          <Input label="IP 地址" value={form.ip} onChange={(e) => set("ip")(e.target.value)} placeholder="如：192.168.10.100" />
          <Input label="MAC 地址" value={form.mac} onChange={(e) => set("mac")(e.target.value)} placeholder="如：48:b0:2d:39:f8:50" />
          <label className="col-span-2 flex cursor-pointer items-center gap-2 text-sm text-ink">
            <input type="checkbox" checked={form.is_enabled} onChange={(e) => set("is_enabled")(e.target.checked)} className="h-4 w-4 rounded border-line accent-accent" />
            启用该设备
          </label>
          <Input label="描述" value={form.description} onChange={(e) => set("description")(e.target.value)} placeholder="备注信息" className="col-span-2" />
        </div>
      </Modal>
    </div>
  );
}