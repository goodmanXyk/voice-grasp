// 轻量 API 客户端：自动携带 JWT，统一错误处理

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE || "http://192.168.10.243:8100";

export class ApiError extends Error {
  status: number;
  code: string;
  constructor(message: string, status: number, code = "error") {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem("tms_token");
}

export function setToken(token: string | null) {
  if (typeof window === "undefined") return;
  if (token) window.localStorage.setItem("tms_token", token);
  else window.localStorage.removeItem("tms_token");
}

export function getUserCache(): Record<string, unknown> | null {
  if (typeof window === "undefined") return null;
  const raw = window.localStorage.getItem("tms_user");
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function setUserCache(user: Record<string, unknown> | null) {
  if (typeof window === "undefined") return;
  if (user) window.localStorage.setItem("tms_user", JSON.stringify(user));
  else window.localStorage.removeItem("tms_user");
}

export async function api<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    cache: "no-store",
  });

  if (res.status === 401 && typeof window !== "undefined") {
    setToken(null);
    setUserCache(null);
    window.location.href = "/login";
    throw new ApiError("登录已失效，请重新登录", 401, "unauthorized");
  }

  if (!res.ok) {
    let message = `请求失败 (${res.status})`;
    let code = "error";
    try {
      const data = await res.json();
      if (data?.message) message = data.message;
      if (data?.code) code = data.code;
    } catch {
      // ignore
    }
    throw new ApiError(message, res.status, code);
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const http = {
  get: <T>(path: string, params?: Record<string, string | number | boolean | undefined>) => {
    const qs = params
      ? Object.entries(params)
          .filter(([, v]) => v !== undefined && v !== "")
          .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
          .join("&")
      : "";
    return api<T>(qs ? `${path}?${qs}` : path);
  },
  post: <T>(path: string, body?: unknown) =>
    api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }),
  patch: <T>(path: string, body?: unknown) =>
    api<T>(path, { method: "PATCH", body: JSON.stringify(body ?? {}) }),
  delete: <T>(path: string) => api<T>(path, { method: "DELETE" }),
};
