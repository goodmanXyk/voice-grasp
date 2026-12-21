"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Bot,
  Building2,
  CheckCircle2,
  Clock3,
  Inbox,
} from "lucide-react";
import { Card } from "@/components/ui/Card";
import { StatCard } from "@/components/ui/StatCard";
import { Badge, type Tone } from "@/components/ui/Badge";
import { EmptyState } from "@/components/ui/EmptyState";
import { Spinner } from "@/components/ui/Spinner";
import { http } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useTMSUpdates } from "@/lib/ws";
import { fmtRelative } from "@/lib/format";
import {
  TASK_STATUS_LABEL,
  TASK_STATUS_TONE,
  type Overview,
  type Task,
} from "@/lib/types";

export default function DashboardPage() {
  const { user } = useAuth();
  const [overview, setOverview] = useState<Overview | null>(null);
  const [recent, setRecent] = useState<Task[]>([]);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    const [ov, tasks] = await Promise.all([
      http.get<Overview>("/api/v1/monitor/overview"),
      http.get<{ items: Task[]; total: number }>("/api/v1/tasks", { page: 1, page_size: 6 }),
    ]);
    setOverview(ov);
    setRecent(tasks.items);
    setLoading(false);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useTMSUpdates(() => {
    void load();
  });

  if (loading && !overview) {
    return (
      <div className="flex justify-center py-24">
        <Spinner className="h-5 w-5 text-ink/70" />
      </div>
    );
  }

  const hour = new Date().getHours();
  const greet = hour < 6 ? "夜深了" : hour < 12 ? "早上好" : hour < 14 ? "中午好" : hour < 18 ? "下午好" : "晚上好";
  const todayDone = overview?.task_completed_today ?? 0;
  const todayFail = overview?.task_failed_today ?? 0;
  const doneTotal = todayDone + todayFail;
  const successRate = doneTotal > 0 ? Math.round((todayDone / doneTotal) * 100) : 100;

  return (
    <div className="space-y-7">
      <div className="animate-slide-up">
        <h1 className="text-[22px] font-medium tracking-tight text-ink">
          {greet}，{user?.display_name ?? ""}
        </h1>
        <p className="mt-1.5 text-sm text-muted">
          设备与任务状态已实时同步，这里是今日运行概览。
        </p>
      </div>

      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-6 animate-slide-up" style={{ animationDelay: "40ms" }}>
        <StatCard
          label="设备在线"
          value={overview?.device_online ?? 0}
          hint={`共 ${overview?.device_total ?? 0} 台设备`}
          icon={<Bot className="h-5 w-5" />}
          tone="green"
        />
        <StatCard
          label="场地数量"
          value={overview?.site_total ?? 0}
          hint="在管场地"
          icon={<Building2 className="h-5 w-5" />}
          tone="violet"
        />
        <StatCard
          label="运行中任务"
          value={overview?.task_running ?? 0}
          hint={`待领取 ${overview?.task_pending ?? 0} · 已领取 ${overview?.task_claimed ?? 0}`}
          icon={<Activity className="h-5 w-5" />}
          tone="blue"
        />
        <StatCard
          label="今日任务"
          value={overview?.task_today ?? 0}
          hint="今日创建"
          icon={<Inbox className="h-5 w-5" />}
          tone="neutral"
        />
        <StatCard
          label="今日完成"
          value={todayDone}
          hint="成功执行"
          icon={<CheckCircle2 className="h-5 w-5" />}
          tone="green"
        />
        <StatCard
          label="今日失败"
          value={todayFail}
          hint={`取消 ${overview?.task_cancelled_today ?? 0}`}
          icon={<AlertTriangle className="h-5 w-5" />}
          tone="red"
        />
      </div>

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
        <Card className="p-6 animate-slide-up">
          <div className="flex items-center justify-between">
            <div>
              <h3 className="text-[15px] font-medium text-ink">今日健康度</h3>
              <p className="mt-0.5 text-[12.5px] text-muted">Health · 成功率</p>
            </div>
            <div className="flex h-10 w-10 items-center justify-center rounded-full bg-emerald-500/15 text-emerald-400">
              <Activity className="h-5 w-5" />
            </div>
          </div>

          <div className="mt-5 flex items-end gap-2">
            <span className="text-[40px] font-semibold leading-none tracking-tight text-ink">
              {successRate}
              <span className="text-xl text-muted">%</span>
            </span>
          </div>

          <div className="mt-4 h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
            <div
              className="h-full rounded-full bg-emerald-400 transition-all duration-700"
              style={{ width: `${successRate}%` }}
            />
          </div>

          <div className="mt-5 grid grid-cols-2 gap-3">
            <div className="rounded-xl bg-white/[0.03] px-4 py-3">
              <div className="flex items-center gap-1.5 text-xs text-muted">
                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" /> 完成
              </div>
              <p className="mt-1 text-lg font-semibold text-ink">{todayDone}</p>
            </div>
            <div className="rounded-xl bg-white/[0.03] px-4 py-3">
              <div className="flex items-center gap-1.5 text-xs text-muted">
                <Clock3 className="h-3.5 w-3.5 text-[#7cb8ff]" /> 待领取
              </div>
              <p className="mt-1 text-lg font-semibold text-ink">{overview?.task_pending ?? 0}</p>
            </div>
          </div>
        </Card>

        <Card className="xl:col-span-2 animate-slide-up">
          <div className="flex items-center justify-between px-6 pt-6">
            <div>
              <h3 className="text-[15px] font-medium text-ink">最近任务</h3>
              <p className="mt-0.5 text-[12.5px] text-muted">Latest Tasks · 实时刷新</p>
            </div>
            <Link
              href="/console/tasks"
              className="group flex items-center gap-1 text-[13px] font-medium text-muted transition-colors hover:text-ink"
            >
              查看全部
              <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
            </Link>
          </div>
          <div className="overflow-x-auto px-3 pb-3 pt-4">
            {recent.length === 0 ? (
              <EmptyState title="还没有任务" description="前往任务管理创建第一个任务" />
            ) : (
              <table className="w-full min-w-[620px] text-sm">
                <thead>
                  <tr className="border-b border-line text-left text-[11px] uppercase tracking-wider text-muted/70">
                    <th className="px-3 py-2.5 font-medium">任务</th>
                    <th className="px-3 py-2.5 font-medium">设备</th>
                    <th className="px-3 py-2.5 font-medium">状态</th>
                    <th className="px-3 py-2.5 text-right font-medium">创建时间</th>
                  </tr>
                </thead>
                <tbody>
                  {recent.map((t) => (
                    <tr key={t.id} className="border-b border-line last:border-0 hover:bg-white/[0.03]">
                      <td className="px-3 py-3.5">
                        <p className="font-medium text-ink">{t.name}</p>
                        <p className="mt-0.5 font-mono text-[11px] text-muted">{t.task_no}</p>
                      </td>
                      <td className="px-3 py-3.5 text-[13px] text-muted">{t.device_name ?? "—"}</td>
                      <td className="px-3 py-3.5">
                        <Badge tone={(TASK_STATUS_TONE[t.status] as Tone) ?? "neutral"} dot>
                          {TASK_STATUS_LABEL[t.status]}
                        </Badge>
                      </td>
                      <td className="px-3 py-3.5 text-right text-xs text-muted">
                        {fmtRelative(t.created_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}