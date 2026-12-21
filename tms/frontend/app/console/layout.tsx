"use client";

import { useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import Link from "next/link";
import {
  Bot,
  Building2,
  ClipboardList,
  LayoutDashboard,
  LogOut,
  MapPin,
  Menu,
  X,
  Zap,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { AuthProvider, useAuth } from "@/lib/auth";
import { Spinner } from "@/components/ui/Spinner";


interface NavItem {
  href: string;
  label: string;
  icon: typeof Bot;
  exact?: boolean;
}

const NAV: { section: string; items: NavItem[] }[] = [
  {
    section: "总览",
    items: [{ href: "/console", label: "工作台", icon: LayoutDashboard, exact: true }],
  },
  {
    section: "资源管理",
    items: [
      { href: "/console/sites", label: "场地管理", icon: Building2 },
      { href: "/console/devices", label: "设备管理", icon: Bot },
      { href: "/console/stations", label: "站点管理", icon: MapPin },
    ],
  },
  {
    section: "任务中心",
    items: [
      { href: "/console/templates", label: "任务模板", icon: ClipboardList },
      { href: "/console/tasks", label: "任务管理", icon: Zap },
    ],
  },
];


function ConsoleShell({ children }: { children: React.ReactNode }) {
  const { user, loading, logout } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!loading && !user) router.replace("/login");
  }, [loading, user, router]);

  useEffect(() => {
    setOpen(false);
  }, [pathname]);

  if (loading || !user) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-canvas">
        <Spinner className="h-5 w-5 text-ink/70" />
      </div>
    );
  }

  const current = NAV.flatMap((g) => g.items).find((n) =>
    n.exact ? pathname === n.href : pathname.startsWith(n.href),
  );

  return (
    <div className="min-h-screen bg-canvas">
      {/* 顶栏 */}
      <header className="sticky top-0 z-30 border-b border-line bg-canvas/80 backdrop-blur-md">
        <div className="flex items-center justify-between px-5 py-3 md:px-8">
          <div className="flex items-center gap-3">
            <button
              onClick={() => setOpen(true)}
              className="rounded-lg p-2 text-muted transition-colors hover:bg-white/5 hover:text-ink"
              aria-label="打开菜单"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div className="flex items-baseline gap-2">
              <h1 className="text-[16px] font-medium text-ink">{current?.label ?? "工作台"}</h1>
              <span className="hidden text-xs text-muted sm:inline">{current?.label ?? ""}</span>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <span className="hidden rounded-full border border-white/10 bg-white/[0.03] px-3 py-1 text-xs text-muted md:inline">
              {new Date().toLocaleDateString("zh-CN", { year: "numeric", month: "long", day: "numeric", weekday: "long" })}
            </span>
            <button
              onClick={logout}
              className="flex h-8 w-8 items-center justify-center rounded-full bg-white text-xs font-medium text-black transition-opacity hover:opacity-80"
              title="退出登录"
            >
              {user.display_name.slice(0, 1)}
            </button>
          </div>
        </div>
      </header>

      {/* 抽屉侧边栏 */}
      {open && (
        <div className="fixed inset-0 z-40">
          <div className="absolute inset-0 animate-fade-in bg-black/60" onClick={() => setOpen(false)} />
          <aside className="absolute inset-y-0 left-0 flex w-64 animate-slide-in-left flex-col border-r border-line bg-surface">
            <div className="flex items-center justify-between px-5 py-5">
              <div className="flex items-center gap-2.5">
                <div className="flex h-9 w-9 items-center justify-center rounded-full bg-white text-black">
                  <Bot className="h-5 w-5" />
                </div>
                <div>
                  <p className="text-[15px] font-medium leading-tight text-ink">TMS 任务平台</p>
                  <p className="text-[11px] text-muted">Robot Task Platform</p>
                </div>
              </div>
              <button
                onClick={() => setOpen(false)}
                className="rounded-lg p-1.5 text-muted transition-colors hover:bg-white/5 hover:text-ink"
                aria-label="关闭菜单"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <nav className="flex-1 overflow-y-auto px-3 pb-4">
              {NAV.map((group) => (
                <div key={group.section} className="mb-5">
                  <p className="mb-1.5 px-3 text-[11px] font-medium uppercase tracking-wider text-muted/70">
                    {group.section}
                  </p>
                  <div className="space-y-0.5">
                    {group.items.map((item) => {
                      const active = item.exact
                        ? pathname === item.href
                        : pathname.startsWith(item.href);
                      const Icon = item.icon;
                      return (
                        <Link
                          key={item.href}
                          href={item.href}
                          onClick={() => setOpen(false)}
                          className={cn(
                            "flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm transition-colors",
                            active
                              ? "bg-white/[0.08] font-medium text-ink"
                              : "text-muted hover:bg-white/5 hover:text-ink",
                          )}
                        >
                          <Icon className={cn("h-[18px] w-[18px]", active ? "text-ink" : "text-muted")} />
                          {item.label}
                        </Link>
                      );
                    })}
                  </div>
                </div>
              ))}
            </nav>

            <div className="border-t border-line p-4">
              <div className="flex items-center gap-3 rounded-xl bg-white/[0.04] px-3 py-2.5">
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-white text-xs font-medium text-black">
                  {user.display_name.slice(0, 1)}
                </div>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[13px] font-medium text-ink">{user.display_name}</p>
                  <p className="text-[11px] text-muted">{user.role === "admin" ? "管理员" : "操作员"}</p>
                </div>
                <button
                  onClick={logout}
                  className="rounded-lg p-2 text-muted transition-colors hover:bg-white/5 hover:text-red-400"
                  title="退出登录"
                >
                  <LogOut className="h-4 w-4" />
                </button>
              </div>
            </div>
          </aside>
        </div>
      )}

      {/* 内容 */}
      <main className="px-5 py-6 md:px-8 md:py-7">{children}</main>
      <footer className="pb-6 text-center text-[11px] text-muted/60">
        TMS · 异构设备任务管理系统 v1.0
      </footer>
    </div>
  );
}

export default function ConsoleLayout({ children }: { children: React.ReactNode }) {
  return (
    <AuthProvider>
      <ConsoleShell>{children}</ConsoleShell>
    </AuthProvider>
  );
}