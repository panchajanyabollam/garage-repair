// Session token for API calls: Clerk's short-lived session token when Clerk is on and signed in,
// otherwise the dev-login token (local/CI only) kept in localStorage.
import { clerkEnabled, clerkGlobal } from "./clerk";

const KEY = "dd_token";

export function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(KEY);
}

export function setStoredToken(token: string | null) {
  if (token) window.localStorage.setItem(KEY, token);
  else window.localStorage.removeItem(KEY);
}

export async function getToken(): Promise<string | null> {
  const stored = getStoredToken();
  if (stored) return stored;
  if (clerkEnabled) return (await clerkGlobal()?.session?.getToken()) ?? null;
  return null;
}

export async function clearSession() {
  setStoredToken(null);
  if (clerkEnabled) await clerkGlobal()?.signOut?.();
}
