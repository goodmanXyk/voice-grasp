"use client";

import { useCallback, useEffect, useRef, useState } from "react";

// Lumi-Coffee 服务地址（可在 .env.local 中覆盖）
const ORDER_API = process.env.NEXT_PUBLIC_ORDER_API_BASE || "http://192.168.10.243:8100";

interface Good {
  id: number;
  name: string;
  price: number;
  original_price?: number | null;
  image?: string | null;
  sales_status?: number | null;
  available: boolean;
  reason?: string | null;
}

interface MenuGroup {
  name: string;
  goods: Good[];
}

interface DeviceStatus {
  code: string;
  name?: string | null;
  sn?: string | null;
  mac?: string | null;
  online: boolean;
  operation_status?: number | null;
  silo_status?: number | null;
  milk_up?: number | null;
  water_flag?: number | null;
}

interface MenuData {
  device: DeviceStatus;
  groups: MenuGroup[];
  fetched_at: string;
}

interface OrderStatus {
  order_no: string;
  task_no?: string | null;
  status: string;
  tms_status?: string | null;
  platform_make_status?: string | null;
  error_message?: string | null;
  total_amount: number;
}

const STATUS_LABEL: Record<string, string> = {
  created: "已提交",
  pending: "待领取",
  claimed: "制作中",
  running: "制作中",
  completed: "可取餐",
  failed: "制作失败",
  cancelled: "已取消",
};

const STATUS_DESC: Record<string, string> = {
  created: "订单已提交，等待咖啡机器人领取…",
  pending: "任务已进入调度队列，咖啡机器人准备领取…",
  claimed: "咖啡机器人已领取任务，开始制作…",
  running: "咖啡制作中，请稍候…",
  completed: "咖啡已制作完成，请取餐 ☕",
  failed: "制作失败，请重新下单或联系工作人员",
};

function fmtPrice(n: number): string {
  return `¥${n.toFixed(2)}`;
}

export default function OrderPage() {
  const [menu, setMenu] = useState<MenuData | null>(null);
  const [menuError, setMenuError] = useState<string | null>(null);
  const [cart, setCart] = useState<Record<number, number>>({});
  const [view, setView] = useState<"menu" | "status">("menu");
  const [orderNo, setOrderNo] = useState<string>("");
  const [order, setOrder] = useState<OrderStatus | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const statusTimer = useRef<ReturnType<typeof setInterval> | null>(null);

  const loadMenu = useCallback(async () => {
    try {
      const res = await fetch(`${ORDER_API}/api/coffee/menu?refresh=true`, { cache: "no-store" });
      if (!res.ok) {
        const body = await res.text().catch(() => "");
        throw new Error(`菜单加载失败(${res.status}) ${body.slice(0, 120)}`);
      }
      const data = (await res.json()) as MenuData;
      setMenu(data);
      setMenuError(null);
    } catch (e) {
      setMenuError(e instanceof Error ? e.message : "无法连接下单服务");
    }
  }, []);

  useEffect(() => {
    void loadMenu();
    const timer = setInterval(() => void loadMenu(), 5000);
    return () => clearInterval(timer);
  }, [loadMenu]);

  const deviceOk = menu?.device?.online && menu.device.operation_status === 1;
  const deviceTip = !menu
    ? "正在连接咖啡机器人…"
    : !menu.device.online
      ? "咖啡机器人离线，暂时无法下单"
      : menu.device.operation_status !== 1
        ? "咖啡机器人未开启运营，暂时无法下单"
        : "在线 · 可下单";

  const cartCount = Object.values(cart).reduce((a, b) => a + b, 0);
  const cartTotal = Object.entries(cart).reduce((sum, [id, qty]) => {
    const good = menu?.groups.flatMap((g) => g.goods).find((x) => x.id === Number(id));
    return sum + (good ? good.price * qty : 0);
  }, 0);

  function addToCart(id: number) {
    setCart((c) => ({ ...c, [id]: (c[id] || 0) + 1 }));
  }
  function removeFromCart(id: number) {
    setCart((c) => {
      const next = { ...c };
      const n = (next[id] || 0) - 1;
      if (n <= 0) delete next[id];
      else next[id] = n;
      return next;
    });
  }

  async function submitOrder() {
    const items = Object.entries(cart)
      .filter(([, qty]) => qty > 0)
      .map(([id, qty]) => ({ device_good_id: Number(id), quantity: qty }));
    if (items.length === 0) return;
    setSubmitting(true);
    setSubmitError(null);
    try {
      const res = await fetch(`${ORDER_API}/api/orders`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error((body as { detail?: string }).detail || `下单失败(${res.status})`);
      }
      const no = (body as { order_no: string }).order_no;
      setOrderNo(no);
      setCart({});
      setView("status");
    } catch (e) {
      setSubmitError(e instanceof Error ? e.message : "下单失败");
    } finally {
      setSubmitting(false);
    }
  }

  const loadOrder = useCallback(async () => {
    if (!orderNo) return;
    try {
      const res = await fetch(`${ORDER_API}/api/orders/${orderNo}`, { cache: "no-store" });
      if (!res.ok) return;
      const data = (await res.json()) as OrderStatus;
      setOrder(data);
      if (data.status === "completed" || data.status === "failed" || data.status === "cancelled") {
        if (statusTimer.current) clearInterval(statusTimer.current);
      }
    } catch {
      // 忽略轮询错误
    }
  }, [orderNo]);

  useEffect(() => {
    if (view !== "status" || !orderNo) return;
    void loadOrder();
    statusTimer.current = setInterval(() => void loadOrder(), 3000);
    return () => {
      if (statusTimer.current) clearInterval(statusTimer.current);
    };
  }, [view, orderNo, loadOrder]);

  if (view === "status") {
    const status = order?.status || "created";
    const done = status === "completed";
    const failed = status === "failed" || status === "cancelled";
    return (
      <main className="flex min-h-screen flex-col bg-[#faf7f2] px-4 py-8">
        <div className="mx-auto w-full max-w-md text-center">
          <div className="mb-2 text-6xl">{done ? "☕" : failed ? "⚠️" : "🛠️"}</div>
          <h1 className="text-2xl font-bold text-neutral-900">{STATUS_LABEL[status] || status}</h1>
          <p className="mt-2 text-sm text-neutral-500">{STATUS_DESC[status] || "处理中…"}</p>
          {order?.task_no && (
            <p className="mt-3 rounded-lg bg-white p-3 text-xs text-neutral-400 shadow-sm">
              任务单号：{order.task_no}　订单号：{order.order_no}
            </p>
          )}
          {order?.platform_make_status && (
            <p className="mt-2 text-xs text-neutral-400">平台制作状态：{order.platform_make_status}</p>
          )}
          {order?.error_message && (
            <p className="mt-2 text-xs text-red-500">{order.error_message}</p>
          )}
          <button
            onClick={() => {
              setOrder(null);
              setOrderNo("");
              setView("menu");
            }}
            className="mt-8 rounded-full bg-neutral-900 px-8 py-3 text-sm font-medium text-white shadow-lg active:scale-95"
          >
            返回点单
          </button>
        </div>
      </main>
    );
  }

  const allGoods = menu?.groups.flatMap((g) => g.goods) || [];

  return (
    <main className="min-h-screen bg-[#faf7f2] pb-28">
      {/* 头部 */}
      <header className="sticky top-0 z-10 bg-gradient-to-br from-[#5b3a29] to-[#8a5a3b] px-4 pb-4 pt-6 text-white shadow-md">
        <div className="mx-auto max-w-md">
          <div className="flex items-center justify-between">
            <h1 className="text-2xl font-bold">☕ 咖啡点单</h1>
            <span className="text-xs opacity-80">JAKA 鲜萃咖啡</span>
          </div>
          <p className="mt-1 text-xs opacity-90">
            {deviceTip}
            {menu?.device?.milk_up != null && menu.device.milk_up > 0 && (
              <span className="ml-2">· 奶量 {menu.device.milk_up.toFixed(1)}</span>
            )}
          </p>
        </div>
      </header>

      {menuError && (
        <div className="mx-auto mt-3 max-w-md px-4">
          <p className="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-600">{menuError}</p>
        </div>
      )}

      {/* 菜单 */}
      <div className="mx-auto max-w-md px-4 pt-4">
        {!menu && !menuError && (
          <p className="py-16 text-center text-sm text-neutral-400">正在加载菜单…</p>
        )}
        {menu?.groups.map((group) => (
          <section key={group.name} className="mb-6">
            <h2 className="mb-3 flex items-center text-base font-semibold text-neutral-800">
              <span className="mr-2 inline-block h-4 w-1 rounded bg-[#8a5a3b]" />
              {group.name}
            </h2>
            <div className="grid grid-cols-2 gap-3">
              {group.goods.map((good) => {
                const qty = cart[good.id] || 0;
                const disabled = !good.available || !deviceOk;
                return (
                  <div
                    key={good.id}
                    className={`overflow-hidden rounded-2xl border bg-white shadow-sm ${
                      disabled ? "border-neutral-200 opacity-60" : "border-neutral-100"
                    }`}
                  >
                    <div className="flex aspect-[4/3] items-center justify-center bg-[#f3ede6]">
                      {good.image ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src={good.image} alt={good.name} className="h-full w-full object-cover" />
                      ) : (
                        <span className="text-4xl">☕</span>
                      )}
                    </div>
                    <div className="p-3">
                      <p className="truncate text-sm font-medium text-neutral-800">{good.name}</p>
                      <p className="mt-1 text-sm font-semibold text-[#8a5a3b]">{fmtPrice(good.price)}</p>
                      {disabled && good.reason ? (
                        <p className="mt-1 truncate text-[11px] text-neutral-400">{good.reason}</p>
                      ) : qty > 0 ? (
                        <div className="mt-1 flex items-center gap-2">
                          <button
                            onClick={() => removeFromCart(good.id)}
                            className="flex h-6 w-6 items-center justify-center rounded-full bg-neutral-100 text-sm active:scale-90"
                            aria-label="减少"
                          >
                            −
                          </button>
                          <span className="w-4 text-center text-sm font-semibold">{qty}</span>
                          <button
                            onClick={() => addToCart(good.id)}
                            className="flex h-6 w-6 items-center justify-center rounded-full bg-[#8a5a3b] text-sm text-white active:scale-90"
                            aria-label="增加"
                          >
                            +
                          </button>
                        </div>
                      ) : (
                        <button
                          onClick={() => addToCart(good.id)}
                          disabled={disabled}
                          className="mt-2 w-full rounded-full border border-[#8a5a3b] py-1 text-xs font-medium text-[#8a5a3b] active:scale-95 disabled:border-neutral-200 disabled:text-neutral-400"
                        >
                          加入
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        ))}
      </div>

      {/* 底部购物车 */}
      <div className="fixed inset-x-0 bottom-0 z-10 border-t border-neutral-200 bg-white/95 px-4 py-3 backdrop-blur">
        <div className="mx-auto flex max-w-md items-center justify-between">
          <div>
            <p className="text-lg font-bold text-neutral-900">{fmtPrice(cartTotal)}</p>
            <p className="text-[11px] text-neutral-400">已选 {cartCount} 件</p>
          </div>
          <button
            onClick={() => void submitOrder()}
            disabled={cartCount === 0 || submitting || !deviceOk}
            className="rounded-full bg-[#8a5a3b] px-8 py-3 text-sm font-semibold text-white shadow-lg active:scale-95 disabled:bg-neutral-300"
          >
            {submitting ? "提交中…" : "下单制作"}
          </button>
        </div>
        {submitError && <p className="mt-2 text-center text-xs text-red-500">{submitError}</p>}
      </div>
    </main>
  );
}
