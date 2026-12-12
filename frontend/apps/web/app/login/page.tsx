"use client";

import { SignIn } from "@clerk/nextjs";
import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Card } from "@/components/ui";
import { api, must } from "@/lib/api";
import { setStoredToken } from "@/lib/auth";
import { clerkEnabled } from "@/lib/clerk";

// Clerk sign-in when Clerk is configured; dev login (pick a demo user) where the API allows it (local/CI).
export default function LoginPage() {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const logins = useQuery({ queryKey: ["dev-logins"], queryFn: () => must(api.GET("/v1/dev/logins")), retry: false });

  async function signIn(tenantId: string, userId: string, role: string) {
    setBusy(userId);
    const { token } = await must(api.POST("/v1/dev/session", { body: { tenant_id: tenantId, user_id: userId } }));
    setStoredToken(token);
    router.replace(role === "technician" ? "/tech" : "/app");
  }

  const byCompany = new Map<string, NonNullable<typeof logins.data>>();
  for (const l of logins.data ?? []) byCompany.set(l.tenant_name, [...(byCompany.get(l.tenant_name) ?? []), l]);

  return (
    <main className="mx-auto max-w-xl p-8">
      <h1 className="text-2xl font-semibold">Sign in</h1>
      {clerkEnabled && (
        <div className="mt-6">
          <SignIn routing="hash" signUpUrl="/signup" fallbackRedirectUrl="/app" />
        </div>
      )}
      {logins.isError && !clerkEnabled && <p className="mt-4 text-slate-600">Sign-in isn&apos;t available here.</p>}
      {logins.data && logins.data.length > 0 && (
        <p className="mt-6 text-sm text-slate-500">
          Demo accounts (development only). New company? <a className="underline" href="/signup">Sign up</a>
        </p>
      )}
      <div className="mt-6 space-y-4">
        {[...byCompany.entries()].map(([company, users]) => (
          <Card key={company}>
            <h2 className="font-medium">{company}</h2>
            <ul className="mt-2 space-y-1">
              {users.map((u) => (
                <li key={u.user_id}>
                  <button
                    className="w-full rounded px-2 py-1.5 text-left hover:bg-slate-100 disabled:opacity-50"
                    disabled={busy !== null}
                    onClick={() => void signIn(u.tenant_id, u.user_id, u.role)}
                  >
                    {u.name} <span className="text-sm text-slate-500">· {u.role}</span>
                  </button>
                </li>
              ))}
            </ul>
          </Card>
        ))}
      </div>
    </main>
  );
}
