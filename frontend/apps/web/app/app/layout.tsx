"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Session, signOut, useSession } from "@/components/session";

function Nav() {
  const { me, t } = useSession();
  const path = usePathname();
  const router = useRouter();
  const items: [string, string][] = [
    ["/app", t.home],
    ["/app/calls", t.calls],
    ["/app/jobs", t.jobs],
    ["/app/callbacks", t.callbacks],
    ["/app/contacts", t.contacts],
    ["/app/settings", t.settings],
  ];
  if (me.role === "owner") items.push(["/app/billing", t.billing]);
  return (
    <header className="border-b border-slate-200 bg-white">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-4 px-4 py-3">
        <span className="font-semibold">{me.tenant.name}</span>
        <nav className="flex flex-wrap gap-1 text-sm">
          {items.map(([href, label]) => {
            const active = href === "/app" ? path === "/app" : path.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                className={`rounded px-2 py-1 ${active ? "bg-slate-900 text-white" : "hover:bg-slate-100"}`}
              >
                {label}
              </Link>
            );
          })}
        </nav>
        <span className="ml-auto text-sm text-slate-500">
          {me.name} · {me.role}
        </span>
        <button className="text-sm text-slate-600 hover:underline" onClick={() => signOut(router)}>
          {t.signOut}
        </button>
      </div>
    </header>
  );
}

export default function StaffLayout({ children }: { children: React.ReactNode }) {
  return (
    <Session app="staff">
      <Nav />
      <main className="mx-auto max-w-6xl p-4">{children}</main>
    </Session>
  );
}
