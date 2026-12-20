export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8104";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly body: unknown,
  ) {
    super(message);
  }
}

let currentToken: string | null = null;
export function setToken(token: string | null) {
  currentToken = token;
}

export function errorMessage(body: unknown, fallback: string): string {
  const b = (body ?? {}) as { detail?: unknown; message?: string };
  if (typeof b.detail === "string") return b.detail;
  if (Array.isArray(b.detail) && b.detail.length > 0) {
    const first = b.detail[0] as { msg?: string; loc?: unknown[] };
    if (first.msg) return first.loc ? `${first.loc.slice(-1)}: ${first.msg}` : first.msg;
  }
  return b.message ?? fallback;
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  form?: FormData;
  signal?: AbortSignal;
  token?: string | null;
  idempotencyKey?: string;
}

function headersFor(init: RequestOptions): Record<string, string> {
  const headers: Record<string, string> = {};
  const token = init.token === undefined ? currentToken : init.token;
  if (token) headers.Authorization = `Bearer ${token}`;
  if (init.idempotencyKey) headers["Idempotency-Key"] = init.idempotencyKey;
  return headers;
}

export async function api<T>(path: string, init: RequestOptions = {}): Promise<T> {
  const headers = headersFor(init);
  let body: BodyInit | undefined;
  if (init.form) body = init.form;
  else if (init.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(init.body);
  }
  const res = await fetch(`${API_URL}${path}`, {
    method: init.method ?? (body === undefined ? "GET" : "POST"),
    headers,
    body,
    signal: init.signal,
  });
  const text = await res.text();
  const parsed: unknown = text ? JSON.parse(text) : null;
  if (!res.ok) throw new ApiError(res.status, errorMessage(parsed, res.statusText), parsed);
  return parsed as T;
}

/** Fetch a binary resource with the bearer token (an <iframe src> can't send one) and return an object URL. */
export async function blobUrl(path: string, signal?: AbortSignal): Promise<string> {
  const res = await fetch(`${API_URL}${path}`, { headers: headersFor({}), signal });
  if (!res.ok) throw new ApiError(res.status, res.statusText, null);
  return URL.createObjectURL(await res.blob());
}

/** One key per user intent: a retried click replays the stored answer instead of acting twice. */
export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}
