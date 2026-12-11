"use client";

import { ClerkProvider, useAuth } from "@clerk/nextjs";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { clerkEnabled, clerkKey } from "@/lib/clerk";

export function Providers({ children }: { children: React.ReactNode }) {
  const [client] = useState(
    () => new QueryClient({ defaultOptions: { queries: { staleTime: 15_000, retry: 1, refetchOnWindowFocus: true } } }),
  );
  const app = <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  if (!clerkEnabled) return app;
  return (
    <ClerkProvider publishableKey={clerkKey} signInUrl="/login" signUpUrl="/signup">
      <WhenClerkLoaded>{app}</WhenClerkLoaded>
    </ClerkProvider>
  );
}

// API calls read Clerk's session token, so wait until Clerk knows whether someone is signed in.
function WhenClerkLoaded({ children }: { children: React.ReactNode }) {
  const { isLoaded } = useAuth();
  return isLoaded ? <>{children}</> : <p className="p-8 text-slate-500">Loading…</p>;
}
