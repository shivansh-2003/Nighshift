// Typed client for the FastAPI backend. Types are generated from its OpenAPI schema (pnpm gen:api).
import type { components } from "./api-types";

type S = components["schemas"];
export type Profile = S["Profile"];
export type Defaults = S["Defaults"];
export type Contact = S["Contact"];
export type Journey = S["Journey"];
export type JourneySummary = S["JourneySummary"];
export type JourneyDetail = S["JourneyDetail"];
export type Draft = S["Draft"];
export type JourneyDraft = S["JourneyDraft"];
export type JourneyChange = S["JourneyChange"];
export type ChangeResult = S["ChangeResult"];
export type Page = S["Page"];
export type Message = S["Message"];
export type Invite = S["Invite"];
export type AlertPage = S["AlertPage"];
export type VoiceSession = S["VoiceSession"];

/** An RFC 9457 problem from the API. Extra members (missing_fields, journey, …) are kept. */
export class ApiError extends Error {
  constructor(
    public status: number,
    public body: { detail?: string; missing_fields?: string[]; [key: string]: unknown },
  ) {
    super(body.detail ?? `Request failed (${status})`);
  }
}

function csrfToken(): string {
  return document.cookie.match(/(?:^|; )ns_csrf=([^;]*)/)?.[1] ?? "";
}

async function send(method: string, path: string, body?: unknown): Promise<Response> {
  return fetch(`/api/v1${path}`, {
    method,
    headers: {
      ...(body === undefined ? {} : { "content-type": "application/json" }),
      ...(method === "GET" ? {} : { "x-csrf-token": decodeURIComponent(csrfToken()) }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

let refreshing: Promise<boolean> | null = null;

/** The access cookie lives 15 minutes; on a 401 rotate the refresh token once and retry. */
async function refreshSession(): Promise<boolean> {
  refreshing ??= send("POST", "/auth/refresh").then((r) => r.ok).finally(() => (refreshing = null));
  return refreshing;
}

export async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response = await send(method, path, body);
  if (response.status === 401 && !path.startsWith("/auth/") && (await refreshSession())) {
    response = await send(method, path, body);
  }
  if (response.status === 401 && !path.startsWith("/auth/")) {
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- called outside React
    window.location.assign(`/sign-in?next=${encodeURIComponent(window.location.pathname)}`);
  }
  if (!response.ok) {
    throw new ApiError(response.status, await response.json().catch(() => ({})));
  }
  return response.status === 204 ? (undefined as T) : response.json();
}

export const get = <T>(path: string) => api<T>("GET", path);
export const post = <T>(path: string, body?: unknown) => api<T>("POST", path, body);
export const patch = <T>(path: string, body?: unknown) => api<T>("PATCH", path, body);
export const put = <T>(path: string, body?: unknown) => api<T>("PUT", path, body);
export const del = <T = void>(path: string) => api<T>("DELETE", path);
