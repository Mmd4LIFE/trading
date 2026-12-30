import { useCallback, useEffect, useRef, useState } from "react";

export const tg = window.Telegram?.WebApp;

export async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(`/api${path}`, {
    method,
    headers: {
      Authorization: `tma ${tg?.initData || ""}`,
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try {
    data = await res.json();
  } catch {
    /* non-JSON error page */
  }
  if (!res.ok) {
    const detail = typeof data?.detail === "string" ? data.detail : `Request failed (${res.status})`;
    throw Object.assign(new Error(detail), { status: res.status });
  }
  return data;
}

export function usePoll(path, ms = 10000) {
  const [state, setState] = useState({ data: null, error: null });
  const current = useRef(path);
  current.current = path;
  const load = useCallback(async () => {
    try {
      const data = await api(path);
      if (current.current === path) setState({ data, error: null });
    } catch (error) {
      if (current.current === path) setState((s) => ({ ...s, error }));
    }
  }, [path]);
  useEffect(() => {
    load();
    const id = setInterval(() => !document.hidden && load(), ms);
    return () => clearInterval(id);
  }, [load, ms]);
  const set = useCallback((data) => setState({ data, error: null }), []);
  return { ...state, reload: load, set };
}
