// Clerk is on when a publishable key is baked into the build (NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY, mapped from
// CLERK_PUBLISHABLE_KEY in next.config). Without it the app uses dev login (local/CI only).
export const clerkKey = process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY ?? "";
export const clerkEnabled = clerkKey.startsWith("pk_");

type ClerkGlobal = { session?: { getToken: () => Promise<string | null> } | null; signOut?: () => Promise<void> };

export function clerkGlobal(): ClerkGlobal | undefined {
  if (typeof window === "undefined") return undefined;
  return (window as unknown as { Clerk?: ClerkGlobal }).Clerk;
}
