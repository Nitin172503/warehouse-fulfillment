import { QueryClient } from "@tanstack/react-query";

export class ApiError extends Error {
  /** `data` holds a structured error body when the server sends one (e.g. a count conflict). */
  constructor(public status: number, message: string, public data?: Record<string, unknown>) {
    super(message);
  }
}

/** JSON fetch against the same-origin API. The session lives in an HttpOnly cookie. */
export async function api<T = unknown>(path: string, opts: { method?: string; body?: unknown; signal?: AbortSignal } = {}): Promise<T> {
  const res = await fetch(path, {
    method: opts.method ?? (opts.body !== undefined ? "POST" : "GET"),
    headers: opts.body !== undefined || (opts.method && opts.method !== "GET") ? { "Content-Type": "application/json" } : undefined,
    body: opts.body !== undefined ? JSON.stringify(opts.body) : opts.method && opts.method !== "GET" ? "{}" : undefined,
    credentials: "same-origin",
    signal: opts.signal,
  });
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    let detail: Record<string, unknown> | undefined;
    try {
      const data = await res.json();
      if (typeof data.detail === "string") message = data.detail;
      else if (Array.isArray(data.detail)) message = data.detail.map((d: { msg: string }) => d.msg).join("; ");
      else if (data.detail && typeof data.detail === "object") { detail = data.detail; message = String(data.detail.message ?? message); }
    } catch {
      /* not JSON */
    }
    if (res.status === 401) window.dispatchEvent(new CustomEvent("wms:unauthorized"));
    throw new ApiError(res.status, message.charAt(0).toUpperCase() + message.slice(1), detail);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

export const post = <T = unknown>(path: string, body: unknown = {}) => api<T>(path, { method: "POST", body });
export const patch = <T = unknown>(path: string, body: unknown) => api<T>(path, { method: "PATCH", body });

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5_000,
      retry: (count, err) => !(err instanceof ApiError && err.status < 500) && count < 2,
      refetchOnWindowFocus: true,
    },
  },
});
