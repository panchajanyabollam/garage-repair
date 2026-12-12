import { createApiClient, type Schemas } from "@doordesk/api-client";
import { getToken } from "./auth";

// Same origin: requests go to /v1/* and the Next route proxies them to the API.
export const api = createApiClient("", getToken);
export type { Schemas };

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Unwrap an openapi-fetch result: data, or throw ApiError with the API's detail. */
export async function must<T>(p: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
  const { data, error, response } = await p;
  if (error !== undefined || data === undefined) {
    const detail = (error as { detail?: unknown } | undefined)?.detail;
    throw new ApiError(response.status, typeof detail === "string" ? detail : `HTTP ${response.status}`);
  }
  return data;
}

export function money(cents: number | null | undefined): string {
  if (cents == null) return "–";
  return (cents / 100).toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
}

export function when(iso: string | null | undefined, tz?: string): string {
  if (!iso) return "–";
  return new Date(iso).toLocaleString("en-US", {
    timeZone: tz,
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function phone(e164: string | null | undefined): string {
  if (!e164) return "–";
  const m = /^\+1(\d{3})(\d{3})(\d{4})$/.exec(e164);
  return m ? `(${m[1]}) ${m[2]}-${m[3]}` : e164;
}
