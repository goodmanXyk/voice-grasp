"use client";

import { useEffect, useRef } from "react";
import { API_BASE, getToken } from "./api";

type Listener = (message: Record<string, unknown>) => void;

const listeners = new Set<Listener>();
let socket: WebSocket | null = null;
let retryDelay = 1000;
let retryTimer: ReturnType<typeof setTimeout> | null = null;
let started = false;

function wsBase(): string {
  return API_BASE.replace(/^http/, "ws");
}

function connect() {
  const token = getToken();
  if (!token || socket || !started) return;
  socket = new WebSocket(`${wsBase()}/api/v1/monitor/ws?token=${encodeURIComponent(token)}`);

  socket.onopen = () => {
    retryDelay = 1000;
  };

  socket.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data as string) as Record<string, unknown>;
      listeners.forEach((fn) => fn(msg));
    } catch {
      // ignore
    }
  };

  socket.onclose = () => {
    socket = null;
    if (started) {
      retryTimer = setTimeout(connect, retryDelay);
      retryDelay = Math.min(retryDelay * 2, 15000);
    }
  };

  socket.onerror = () => {
    socket?.close();
  };
}

function ensureSocket() {
  if (!started) {
    started = true;
    connect();
  } else if (!socket) {
    connect();
  }
}

export function subscribeTMS(fn: Listener): () => void {
  listeners.add(fn);
  ensureSocket();
  return () => {
    listeners.delete(fn);
    if (listeners.size === 0) {
      started = false;
      if (retryTimer) clearTimeout(retryTimer);
      socket?.close();
      socket = null;
    }
  };
}

/**
 * 订阅后端实时推送。事件触发时调用回调（用于刷新数据）。
 */
export function useTMSUpdates(onEvent: (msg: Record<string, unknown>) => void) {
  const ref = useRef(onEvent);
  ref.current = onEvent;
  useEffect(() => {
    return subscribeTMS((msg) => ref.current(msg));
  }, []);
}