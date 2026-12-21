"use client";

import { useCallback, useEffect, useState } from "react";
import { Info } from "lucide-react";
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
  STEP_ACTION_LABEL,
  type Page,
  type Site,
  type Template,
  type TemplateDetail,
} from "@/lib/types";

interface FormState {
  site_id: string;
  name: string;
  code: string;
  template_type: string;
  description: string;
  is_enabled: boolean;
}

const emptyForm: FormState = {
  site_id: "",
  name: "",
  code: "",
  template_type: "货架",
  description: "",
  is_enabled: true,
};

export default function TemplatesPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const { show } = useToast();

  const [data, setData] = useState<Page<Template> | null>(null);
  const [sites, setSites] = useState<Site[]>([]);
  const [keyword, setKeyword] = useState("");
  const [siteId, setSiteId] = useState("");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);

  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<Template | null>(null);
  const [form, setForm] = useState<FormState>(emptyForm);
  const [saving, setSaving] = useState(false);

  const [detail, setDetail] = useState<TemplateDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await http.get<Page<Template>>("/api/v1/templates", {
        keyword: keyword || undefined,
        site_id: siteId || undefined,
        page,
        page_size: 10,
      });
      setData(res);
    } catch (e) {
      show(e instanceof Error ? e.message : "加载失败", "error");
    } finally {
      setLoading(false);
    }
  }, [keyword, siteId, page, show]);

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
    setFormOpen(true);
  }

  function openEdit(tpl: Template) {
    setEditing(tpl);
    setDetail(null);
    setForm({
      site_id: tpl.site_id,
      name: tpl.name,
      code: tpl.code,
      template_type: tpl.template_type,
      description: tpl.description ?? "",
      is_enabled: tpl.is_enabled,
    });
    setFormOpen(true);
  }

  async function openDetail(tpl: Template) {
    setDetailLoading(true);
    setDetail(null);
    try {
      const d = await http.get<TemplateDetail>(`/api/v1/templates/${tpl.id}`);
      setDetail(d);
    } catch (e) {
      show(e instanceof Error ? e.message : "加载失败", "error");
    } finally {
      setDetailLoading(false);
    }
  }

  async function handleSave() {
    if (!form.site_id || !form.name || !form.code) {
      show("请选择场地并填写名称、编号", "error");
      return;
    }
    setSaving(true);
    try {
      const body = {
        site_id: form.site_id,
        name: form.name,
        code: form.code,
        template_type: form.template_type,
        description: form.description || null,
        is_enabled: form.is_enabled,
      };
      if (editing) {
        await http.patch(`/api/v1/templates/${editing.id}`, body);
        show("模板已更新");
      } else {
        await http.post("/api/v1/templates", body);
        show("模板已创建，请到「站点管理」中把站点绑定到本模板（加入点位集合）");
      }
      setFormOpen(false);
      await load();
    } catch (e) {
      show(e instanceof Error ? e.message : "保存失败", "error");
    } finally {
      setSaving(false);
    }
  }

  async function handleToggle(tpl: Template) {
    try {
      await http.patch(`/api/v1/templates/${tpl.id}`, { is_enabled: !tpl.is_enabled });
      show(tpl.is_enabled ? "模板已禁用" : "模板已启用");
      await load();
    } catch (e) {
      show(e instanceof Error ? e.message : "操作失败", "error");
    }
  }

  async function handleDelete(tpl: Template) {
    if (!window.confirm(`确认删除模板「${tpl.name}」？被任务引用时无法删除。`)) return;
    try {
      await http.delete(`/api/v1/templates/${tpl.id}`);
      show("模板已删除");
      await load();
    } catch (e) {
      show(e instanceof Error ? e.message : "删除失败", "error");
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Input
          placeholder="搜索模板名称 / 编号"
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
        <Button variant="secondary" shape="rounded" size="sm" className="h-9" onClick={load}>查询</Button>
        {isAdmin && <Button size="sm" className="h-9" onClick={openCreate}>+ 新增模板</Button>}
      </div>

      <Card className="overflow-hidden">
        {loading && !data ? (
          <div className="flex justify-center py-20"><Spinner className="h-6 w-6 text-[#7cb8ff]" /></div>
        ) : data && data?.items?.length === 0 ? (
          <EmptyState title="暂无模板" description="先创建模板，再到站点管理中把站点绑定到模板" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[860px] text-sm">
              <thead>
                <tr className="border-b border-line text-left text-[11px] uppercase tracking-wider text-muted/70">
                  <th className="px-5 py-3 font-medium">模板</th>
                  <th className="px-5 py-3 font-medium">场地</th>
                  <th className="px-5 py-3 font-medium">类型</th>
                  <th className="px-5 py-3 font-medium">站点数</th>
                  <th className="px-5 py-3 font-medium">状态</th>
                  <th className="px-5 py-3 font-medium">创建时间</th>
                  <th className="px-5 py-3 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {data?.items?.map((t) => (
                  <tr key={t.id} className="border-b border-line/60 last:border-0 hover:bg-white/[0.03]">
                    <td className="px-5 py-3">
                      <p className="font-medium text-ink">{t.name}</p>
                      <p className="font-mono text-[12px] text-muted">{t.code}</p>
                    </td>
                    <td className="px-5 py-3 text-muted">{t.site_name ?? "—"}</td>
                    <td className="px-5 py-3 text-muted">{t.template_type}</td>
                    <td className="px-5 py-3">
                      <Badge tone="blue">{t.step_count} 个站点</Badge>
                    </td>
                    <td className="px-5 py-3">
                      <Badge tone={t.is_enabled ? "green" : "gray"}>{t.is_enabled ? "启用" : "禁用"}</Badge>
                    </td>
                    <td className="px-5 py-3 text-[13px] text-muted">{fmtDateTime(t.created_at)}</td>
                    <td className="px-5 py-3 text-right whitespace-nowrap">
                      <button onClick={() => openDetail(t)} className="rounded-lg px-2 py-1 text-sm text-muted hover:bg-white/5 hover:text-white">详情</button>
                      {isAdmin && (
                        <>
                          <button onClick={() => openEdit(t)} className="rounded-lg px-2 py-1 text-sm text-muted hover:bg-white/5 hover:text-white">编辑</button>
                          <button onClick={() => handleToggle(t)} className="rounded-lg px-2 py-1 text-sm text-muted hover:bg-white/5 hover:text-white">{t.is_enabled ? "禁用" : "启用"}</button>
                          <button onClick={() => handleDelete(t)} className="rounded-lg px-2 py-1 text-sm text-red-400 hover:bg-red-500/10">删除</button>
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

      {/* 详情弹窗 */}
      <Modal
        open={!!detail}
        onClose={() => setDetail(null)}
        title={detail?.name ?? "模板详情"}
        subtitle={detail ? `${detail.code} · ${detail.site_name ?? ""}` : ""}
        width="max-w-2xl"
        footer={
          <>
            {isAdmin && detail && (
              <Button variant="secondary" onClick={() => openEdit(detail)}>编辑模板</Button>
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
              <div className="rounded-xl bg-white/[0.03] px-4 py-3">
                <p className="text-xs text-muted">模板类型</p>
                <p className="mt-0.5 font-medium text-ink">{detail.template_type}</p>
              </div>
              <div className="rounded-xl bg-white/[0.03] px-4 py-3">
                <p className="text-xs text-muted">绑定站点数</p>
                <p className="mt-0.5 font-medium text-ink">{detail.step_count}</p>
              </div>
              <div className="rounded-xl bg-white/[0.03] px-4 py-3">
                <p className="text-xs text-muted">状态</p>
                <p className="mt-0.5 font-medium text-ink">{detail.is_enabled ? "启用" : "禁用"}</p>
              </div>
            </div>
            {detail.description && <p className="text-sm text-muted">{detail.description}</p>}
            <div>
              <p className="mb-2 text-sm font-medium text-ink">点位集合（该场景下可导航的站点）</p>
              {detail.steps.length === 0 ? (
                <div className="flex items-center gap-2 rounded-xl bg-white/[0.03] px-4 py-3 text-sm text-muted">
                  <Info className="h-4 w-4 text-[#7cb8ff]" />
                  尚未绑定站点：请到「站点管理」新建/编辑站点时选择本模板，加入点位集合
                </div>
              ) : (
                <ol className="space-y-2">
                  {detail.steps.map((s, i) => (
                    <li key={s.id} className="flex items-center gap-3 rounded-xl border border-line bg-surface px-4 py-2.5 text-sm">
                      <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-white/[0.08] text-xs font-semibold text-ink">{i + 1}</span>
                      <span className="flex-1 font-medium text-ink">{s.station_name ?? s.station_code ?? "—"}</span>
                      <Badge tone="neutral">{STEP_ACTION_LABEL[s.action]}</Badge>
                      <span className="font-mono text-[12px] text-muted">{s.station_code}</span>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </div>
        ) : null}
      </Modal>

      {/* 新建/编辑弹窗 */}
      <Modal
        open={formOpen}
        onClose={() => setFormOpen(false)}
        title={editing ? "编辑模板" : "新增模板"}
        subtitle={editing ? editing.code : "Template · 站点在「站点管理」中绑定"}
        footer={
          <>
            <Button variant="secondary" onClick={() => setFormOpen(false)}>取消</Button>
            <Button onClick={handleSave} loading={saving}>保存</Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-4">
            <Select label="所属场地" value={form.site_id} onChange={(v) => setForm((f) => ({ ...f, site_id: v }))} placeholder="请选择场地" options={sites.map((s) => ({ value: s.id, label: s.name }))} />
            <Input label="模板类型" value={form.template_type} onChange={(e) => setForm((f) => ({ ...f, template_type: e.target.value }))} placeholder="如：配送" />
            <Input label="模板名称" value={form.name} onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} placeholder="如：咖啡配送模板" />
            <Input label="模板编号" value={form.code} disabled={!!editing} onChange={(e) => setForm((f) => ({ ...f, code: e.target.value }))} placeholder="如：TPL-COFFEE" />
            <Input label="描述" value={form.description} onChange={(e) => setForm((f) => ({ ...f, description: e.target.value }))} placeholder="模板说明" className="col-span-2" />
            <label className="col-span-2 flex cursor-pointer items-center gap-2 text-sm text-ink">
              <input type="checkbox" checked={form.is_enabled} onChange={(e) => setForm((f) => ({ ...f, is_enabled: e.target.checked }))} className="h-4 w-4 rounded border-white/10 bg-white/[0.03] accent-white" />
              启用该模板
            </label>
          </div>
          <div className="flex items-start gap-2 rounded-xl bg-white/[0.03] px-4 py-3 text-sm text-muted">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#7cb8ff]" />
            <span>模板不需要添加站点步骤。请到「站点管理」新建/编辑站点时选择本模板，站点即加入该模板的「点位集合」，机器人可导航；执行顺序由机器人程序按流程自行决定。</span>
          </div>
        </div>
      </Modal>
    </div>
  );
}