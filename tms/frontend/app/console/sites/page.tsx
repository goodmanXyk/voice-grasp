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
import { http, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { fmtDateTime } from "@/lib/format";
import { SITE_STATUS_LABEL, type Page, type Site } from "@/lib/types";

interface FormState {
  name: string;
  code: string;
  address: string;
  manager: string;
  phone: string;
  status: "active" | "suspended";
  remark: string;
}

const emptyForm: FormState = {
  name: "",
  code: "",
  address: "",
  manager: "",
  phone: "",
  status: "active",
  remark: "",
};

export default function SitesPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const { show } = useToast();

  const [data, setData] = useState<Page<Site> | null>(null);
  const [keyword, setKeyword] = useState("");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<Site | null>(null);
  const [form, setForm] = useState<FormState>(emptyForm);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await http.get<Page<Site>>("/api/v1/sites", {
        keyword: keyword || undefined,
        page,
        page_size: 10,
      });
      setData(res);
    } catch (e) {
      show(e instanceof Error ? e.message : "加载失败", "error");
    } finally {
      setLoading(false);
    }
  }, [keyword, page, show]);

  useEffect(() => {
    void load();
  }, [load]);

  function openCreate() {
    setEditing(null);
    setForm(emptyForm);
    setModalOpen(true);
  }

  function openEdit(site: Site) {
    setEditing(site);
    setForm({
      name: site.name,
      code: site.code,
      address: site.address ?? "",
      manager: site.manager ?? "",
      phone: site.phone ?? "",
      status: site.status,
      remark: site.remark ?? "",
    });
    setModalOpen(true);
  }

  async function handleSave() {
    if (!form.name || !form.code) {
      show("请填写名称和编号", "error");
      return;
    }
    setSaving(true);
    try {
      if (editing) {
        await http.patch(`/api/v1/sites/${editing.id}`, {
          name: form.name,
          address: form.address || null,
          manager: form.manager || null,
          phone: form.phone || null,
          status: form.status,
          remark: form.remark || null,
        });
        show("场地已更新");
      } else {
        await http.post("/api/v1/sites", {
          name: form.name,
          code: form.code,
          address: form.address || null,
          manager: form.manager || null,
          phone: form.phone || null,
          status: form.status,
          remark: form.remark || null,
        });
        show("场地已创建");
      }
      setModalOpen(false);
      setPage(1);
      await load();
    } catch (e) {
      show(e instanceof Error ? e.message : "保存失败", "error");
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(site: Site) {
    if (!window.confirm(`确认删除场地「${site.name}」？有关联资源时将无法删除。`)) return;
    try {
      await http.delete(`/api/v1/sites/${site.id}`);
      show("场地已删除");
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
            placeholder="搜索名称 / 编号 / 负责人"
            value={keyword}
            onChange={(e) => {
              setKeyword(e.target.value);
              setPage(1);
            }}
            className="h-9 w-56"
          />
          <Button variant="secondary" shape="rounded" size="sm" className="h-9" onClick={load}>查询</Button>
          {isAdmin && <Button size="sm" className="h-9" onClick={openCreate}>+ 新增场地</Button>}
      </div>

      <Card className="overflow-hidden">
        {loading && !data ? (
          <div className="flex justify-center py-20"><Spinner className="h-6 w-6 text-[#7cb8ff]" /></div>
        ) : data && data?.items?.length === 0 ? (
          <EmptyState title="暂无场地" description="新增场地后，设备与站点将按场地分组管理" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[760px] text-sm">
              <thead>
                <tr className="border-b border-line text-left text-xs text-muted/60">
                  <th className="px-5 py-3 font-medium">名称</th>
                  <th className="px-5 py-3 font-medium">编号</th>
                  <th className="px-5 py-3 font-medium">地址</th>
                  <th className="px-5 py-3 font-medium">负责人</th>
                  <th className="px-5 py-3 font-medium">电话</th>
                  <th className="px-5 py-3 font-medium">状态</th>
                  <th className="px-5 py-3 font-medium">创建时间</th>
                  <th className="px-5 py-3 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {data?.items?.map((s) => (
                  <tr key={s.id} className="border-b border-line last:border-0 hover:bg-white/[0.04]/60">
                    <td className="px-5 py-3 font-medium text-ink">{s.name}</td>
                    <td className="px-5 py-3 font-mono text-xs text-muted">{s.code}</td>
                    <td className="px-5 py-3 text-muted">{s.address ?? "—"}</td>
                    <td className="px-5 py-3 text-muted">{s.manager ?? "—"}</td>
                    <td className="px-5 py-3 text-muted">{s.phone ?? "—"}</td>
                    <td className="px-5 py-3">
                      <Badge tone={s.status === "active" ? "green" : "gray"}>{SITE_STATUS_LABEL[s.status]}</Badge>
                    </td>
                    <td className="px-5 py-3 text-xs text-muted/60">{fmtDateTime(s.created_at)}</td>
                    <td className="px-5 py-3 text-right whitespace-nowrap">
                      {isAdmin ? (
                        <>
                          <button onClick={() => openEdit(s)} className="rounded-lg px-2 py-1 text-[13px] text-[#7cb8ff] hover:bg-[#0285ff]/15">编辑</button>
                          <button onClick={() => handleDelete(s)} className="rounded-lg px-2 py-1 text-[13px] text-red-400 hover:bg-red-500/100/10">删除</button>
                        </>
                      ) : (
                        <span className="text-xs text-muted/60">—</span>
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
        title={editing ? "编辑场地" : "新增场地"}
        subtitle={editing ? editing.code : "Site · 场地是资源分组单元"}
        footer={
          <>
            <Button variant="secondary" onClick={() => setModalOpen(false)}>取消</Button>
            <Button onClick={handleSave} loading={saving}>保存</Button>
          </>
        }
      >
        <div className="grid grid-cols-2 gap-4">
          <Input label="场地名称" value={form.name} onChange={(e) => set("name")(e.target.value)} placeholder="如：东京闪电仓" />
          <Input label="场地编号" value={form.code} disabled={!!editing} onChange={(e) => set("code")(e.target.value)} placeholder="如：SITE-001" />
          <Input label="负责人" value={form.manager} onChange={(e) => set("manager")(e.target.value)} placeholder="负责人姓名" />
          <Input label="联系电话" value={form.phone} onChange={(e) => set("phone")(e.target.value)} placeholder="手机号" />
          <Select
            label="状态"
            value={form.status}
            onChange={set("status")}
            options={[
              { value: "active", label: "启用" },
              { value: "suspended", label: "停用" },
            ]}
          />
          <Input label="地址" value={form.address} onChange={(e) => set("address")(e.target.value)} placeholder="场地地址" className="col-span-2" />
          <Input label="备注" value={form.remark} onChange={(e) => set("remark")(e.target.value)} placeholder="备注信息" className="col-span-2" />
        </div>
      </Modal>
    </div>
  );
}