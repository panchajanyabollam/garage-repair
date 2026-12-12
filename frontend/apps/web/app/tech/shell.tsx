"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { Session, signOut, useSession } from "@/components/session";

function Bar() {
  const { me, t } = useSession();
  const router = useRouter();
  return (
    <header className="sticky top-0 flex items-center gap-3 bg-slate-900 px-4 py-3 text-white">
      <Link href="/tech" className="font-semibold">
        {me.name}
      </Link>
      <span className="text-sm text-slate-300">{me.tenant.name}</span>
      <button className="ml-auto text-sm text-slate-300" onClick={() => signOut(router)}>
        {t.signOut}
      </button>
    </header>
  );
}

export function TechShell({ children }: { children: React.ReactNode }) {
  return (
    <Session app="tech">
      <Bar />
      <main className="mx-auto max-w-md p-3">{children}</main>
    </Session>
  );
}
