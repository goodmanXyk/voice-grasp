"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Bot } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { useToast } from "@/components/ui/Toast";
import { AuthProvider, useAuth } from "@/lib/auth";

function LoginForm() {
  const { login } = useAuth();
  const router = useRouter();
  const { show } = useToast();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!username || !password) {
      show("请输入用户名和密码", "error");
      return;
    }
    setLoading(true);
    try {
      await login(username, password);
      show("登录成功，欢迎回来");
      router.push("/console");
    } catch (err) {
      show(err instanceof Error ? err.message : "登录失败", "error");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="relative flex min-h-screen items-center justify-center overflow-hidden bg-canvas px-4">
      {/* 品牌光晕 */}
      <div className="pointer-events-none absolute inset-0">
        <div className="absolute -top-40 left-1/2 h-[420px] w-[720px] -translate-x-1/2 rounded-full bg-[#0285ff]/10 blur-[120px]" />
        <div className="absolute bottom-0 right-0 h-72 w-96 rounded-full bg-white/[0.04] blur-[100px]" />
      </div>

      <div className="relative w-full max-w-[400px] animate-slide-up">
        <div className="mb-8 text-center">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-white text-black">
            <Bot className="h-6 w-6" />
          </div>
          <h1 className="mt-5 text-2xl font-medium tracking-tight text-ink">
            欢迎回来
          </h1>
          <p className="mt-2 text-sm text-muted">
            登录以继续使用 TMS · 异构设备任务调度平台
          </p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <Input
            label="用户名"
            placeholder="请输入用户名"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            autoFocus
            autoComplete="username"
          />
          <Input
            label="密码"
            type="password"
            placeholder="请输入密码"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
          />
          <Button type="submit" className="mt-2 w-full py-2.5" loading={loading}>
            登录 / Continue
          </Button>
        </form>

        <p className="mt-6 text-center text-xs text-muted/70">
          默认管理员：admin · 由本地配置
        </p>
      </div>
    </main>
  );
}

export default function LoginPage() {
  return (
    <AuthProvider>
      <LoginForm />
    </AuthProvider>
  );
}