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
import { fmtDateTime } from "@/lib/format";
import {
  STATION_TRIGGER_LABEL,
  STATION_TYPE_LABEL,
  type Page,
  type Site,
  type Station,
  type Template,
} from "@/lib/types";

interface FormState {
  site_id: string;
  name: string;
  code: string;
  x: string;
  y: string;
  r: string;
  variable_name: string;
  slot_no: string;
  trigger_type: "no_trigger" | "trigger" | "block";
  station_type: "work" | "safe" | "temp_pickup" | "fridge_safe" | "pick_frame" | "put_frame";
  template_id: string;
  template_seq: string;
  description: string;
}

const emptyForm: FormState = {
  site_id: "",
  name: "",
  code: "",
  x: "0",
  y: "0",
  r: "0",
  variable_name: "",
  slot_no: "",
  trigger_type: "no_trigger",
  station_type: "work",
  template_id: "",
  template_seq: "",
  description: "",
};

export default function StationsPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const { show } = useToast();

  const [data, setData] = useState<Page<Station> | null>(null);
  const [sites, setSites] = useState<Site[]>([]);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [keyword, setKeyword] = useState("");
  const [siteId, setSiteId] = useState("");
  const [stationType, setStationType] = useState("");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<Station | null>(null);
  const [form, setForm] = useState<FormState>(emptyForm);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await http.get<Page<Station>>("/api/v1/stations", {
        keyword: keyword || undefined,
        site_id: siteId || undefined,
        station_type: stationType || undefined,
        page,
        page_size: 10,
      });
      setData(res);
    } catch (e) {
      show(e instanceof Error ? e.message : "加载失败", "error");
    } finally {
      setLoading(false);
    }
  }, [keyword, siteId, stationType, page, show]);

  const loadOptions = useCallback(async () => {
    try {
      const [s, t] = await Promise.all([
        http.get<Page<Site>>("/api/v1/sites", { page: 1, page_size: 100 }),
        http.get<Page<Template>>("/api/v1/templates", { page: 1, page_size: 100 }),
      ]);
      setSites(s.items);
      setTemplates(t.items);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    void loadOptions();
  }, [loadOptions]);

  function openCreate() {
    setEditing(null);
    setForm({ ...emptyForm, site_id: siteId || sites[0]?.id || "" });
    setModalOpen(true);
  }

  function openEdit(st: Station) {
    setEditing(st);
    setForm({
      site_id: st.site_id,
      name: st.name,
      code: st.code,
      x: String(st.x),
      y: String(st.y),
      r: String(st.r),
      variable_name: st.variable_name ?? "",
      slot_no: st.slot_no ?? "",
      trigger_type: st.trigger_type,
      station_type: st.station_type,
      template_id: st.template_id ?? "",
      template_seq: st.template_seq !== null && st.template_seq !== undefined ? String(st.template_seq) : "",
      description: st.description ?? "",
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
      const body: Record<string, unknown> = {
        site_id: form.site_id,
        name: form.name,
        code: form.code,
        x: Number(form.x),
        y: Number(form.y),
        r: Number(form.r || 0),
        variable_name: form.variable_name || null,
        slot_no: form.slot_no || null,
        trigger_type: form.trigger_type,
        station_type: form.station_type,
        description: form.description || null,
      };
      if (form.template_id) {
        body.template_id = form.template_id;
        if (form.template_seq !== "") body.template_seq = Number(form.template_seq);
      } else {
        body.template_id = null;
      }
      if (editing) {
        await http.patch(`/api/v1/stations/${editing.id}`, body);
        show("站点已更新");
      } else {
        await http.post("/api/v1/stations", body);
        show(form.template_id ? "站点已创建并绑定到模板" : "站点已创建");
      }
      setModalOpen(false);
      await load();
    } catch (e) {
      show(e instanceof Error ? e.message : "保存失败", "error");
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(st: Station) {
    if (!window.confirm(`确认删除站点「${st.name}」？已绑定模板时无法删除。`)) return;
    try {
      await http.delete(`/api/v1/stations/${st.id}`);
      show("站点已删除");
      await load();
    } catch (e) {
      show(e instanceof Error ? e.message : "删除失败", "error");
    }
  }

  const set = (k: keyof FormState) => (v: string) => setForm((f) => ({ ...f, [k]: v }));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Input
          placeholder="搜索名称 / 编号 / 变量"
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
          value={stationType}
          onChange={(v) => { setStationType(v); setPage(1); }}
          placeholder="全部类型"
          options={Object.entries(STATION_TYPE_LABEL).map(([value, label]) => ({ value, label }))}
          className="w-28"
        />
        <Button variant="secondary" shape="rounded" size="sm" className="h-9" onClick={load}>查询</Button>
        {isAdmin && <Button size="sm" className="h-9" onClick={openCreate}>+ 新增站点</Button>}
      </div>

      <Card className="overflow-hidden">
        {loading && !data ? (
          <div className="flex justify-center py-20"><Spinner className="h-6 w-6 text-[#7cb8ff]" /></div>
        ) : data && data?.items?.length === 0 ? (
          <EmptyState title="暂无站点" description="新建站点时可选择绑定的任务模板" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[1080px] text-sm">
              <thead>
                <tr className="border-b border-line text-left text-[11px] uppercase tracking-wider text-muted/70">
                  <th className="px-5 py-3 font-medium">站点</th>
                  <th className="px-5 py-3 font-medium">场地</th>
                  <th className="px-5 py-3 font-medium">坐标 (x, y, r)</th>
                  <th className="px-5 py-3 font-medium">变量名</th>
                  <th className="px-5 py-3 font-medium">库位</th>
                  <th className="px-5 py-3 font-medium">类型</th>
                  <th className="px-5 py-3 font-medium">触发</th>
                  <th className="px-5 py-3 font-medium">绑定模板</th>
                  <th className="px-5 py-3 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {data?.items?.map((st) => (
                  <tr key={st.id} className="border-b border-line/60 last:border-0 hover:bg-white/[0.03]">
                    <td className="px-5 py-3">
                      <p className="font-medium text-ink">{st.name}</p>
                      <p className="font-mono text-[12px] text-muted">{st.code}</p>
                    </td>
                    <td className="px-5 py-3 text-muted">{st.site_name ?? "—"}</td>
                    <td className="px-5 py-3 font-mono text-[12px] text-muted">
                      {st.x.toFixed(3)}, {st.y.toFixed(3)}, {st.r.toFixed(1)}
                    </td>
                    <td className="px-5 py-3 text-muted">{st.variable_name ?? "—"}</td>
                    <td className="px-5 py-3 text-muted">{st.slot_no ?? "—"}</td>
                    <td className="px-5 py-3">
                      <Badge tone="neutral">{STATION_TYPE_LABEL[st.station_type]}</Badge>
                    </td>
                    <td className="px-5 py-3">
                      <Badge tone={st.trigger_type === "trigger" ? "amber" : st.trigger_type === "block" ? "red" : "gray"}>
                        {STATION_TRIGGER_LABEL[st.trigger_type]}
                      </Badge>
                    </td>
                    <td className="px-5 py-3">
                      {st.template_id ? (
                        <Badge tone="blue" dot>
                          {st.template_name ?? "已绑定"}
                        </Badge>
                      ) : (
                        <span className="text-muted/60">未绑定</span>
                      )}
                    </td>
                    <td className="px-5 py-3 text-right whitespace-nowrap">
                      {isAdmin ? (
                        <>
                          <button onClick={() => openEdit(st)} className="rounded-lg px-2 py-1 text-sm text-muted hover:bg-white/5 hover:text-white">编辑</button>
                          <button onClick={() => handleDelete(st)} className="rounded-lg px-2 py-1 text-sm text-red-400 hover:bg-red-500/10">删除</button>
                        </>
                      ) : (
                        <span className="text-muted/60">—</span>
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
        title={editing ? "编辑站点" : "新增站点"}
        subtitle={editing ? editing.code : "Station · 可绑定任务模板"}
        width="max-w-2xl"
        footer={
          <>
            <Button variant="secondary" onClick={() => setModalOpen(false)}>取消</Button>
            <Button onClick={handleSave} loading={saving}>保存</Button>
          </>
        }
      >
        <div className="grid grid-cols-2 gap-4">
          <Select label="所属场地" value={form.site_id} onChange={set("site_id")} placeholder="请选择场地" options={sites.map((s) => ({ value: s.id, label: s.name }))} />
          <Select label="站点类型" value={form.station_type} onChange={set("station_type")} options={Object.entries(STATION_TYPE_LABEL).map(([value, label]) => ({ value, label }))} />
          <Input label="站点名称" value={form.name} onChange={(e) => set("name")(e.target.value)} placeholder="如：出餐口" />
          <Input label="站点编号" value={form.code} disabled={!!editing} onChange={(e) => set("code")(e.target.value)} placeholder="如：OUT-1" />
          <Input label="X 坐标" type="number" step="0.001" value={form.x} onChange={(e) => set("x")(e.target.value)} />
          <Input label="Y 坐标" type="number" step="0.001" value={form.y} onChange={(e) => set("y")(e.target.value)} />
          <Input label="朝向 R" type="number" step="0.1" value={form.r} onChange={(e) => set("r")(e.target.value)} />
          <Select label="触发类型" value={form.trigger_type} onChange={set("trigger_type")} options={Object.entries(STATION_TRIGGER_LABEL).map(([value, label]) => ({ value, label }))} />
          <Select
            label="绑定任务模板（可选）"
            value={form.template_id}
            onChange={(v) => setForm((f) => ({ ...f, template_id: v }))}
            placeholder="不绑定"
            options={templates.map((t) => ({ value: t.id, label: `${t.name}（${t.site_name ?? ""}）` }))}
          />
          <Input label="变量名称" value={form.variable_name} onChange={(e) => set("variable_name")(e.target.value)} placeholder="变量名" />
          <Input label="库位" value={form.slot_no} onChange={(e) => set("slot_no")(e.target.value)} placeholder="库位编号" />
          <Input label="描述" value={form.description} onChange={(e) => set("description")(e.target.value)} placeholder="备注" className="col-span-2" />
        </div>
      </Modal>
    </div>
  );
}