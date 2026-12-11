// Session token for API calls. Dev login (local/CI) stores a signed dev token; with Clerk configured the
// token comes from Clerk's session (wired when Clerk keys exist, see docs/HUMAN_TODO.md).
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
  return getStoredToken();
}
