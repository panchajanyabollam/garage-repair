"use client";

import { useQuery } from "@tanstack/react-query";
import { useSession } from "@/components/session";
import { TalkToAI } from "@/components/talk-to-ai";
import { Badge, Card, RowLink, Stat, Table } from "@/components/ui";
import { api, money, must, phone, when } from "@/lib/api";

export default function HomePage() {
  const { me, t } = useSession();
  const home = useQuery({ queryKey: ["home"], queryFn: () => must(api.GET("/v1/home")) });
  const h = home.data;
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
        <Stat label={t.callsToday} value={h?.calls_today ?? "…"} />
        <Stat label={t.emergencies} value={h?.emergencies_today ?? "…"} tone={h?.emergencies_today ? "alert" : undefined} />
        <Stat label={t.bookings} value={h?.bookings_today ?? "…"} />
        <Stat label={t.visitsToday} value={h?.visits_today ?? "…"} />
        <Stat label={t.openCallbacks} value={h?.open_callbacks ?? "…"} />
        <Stat label={t.recovered} value={h ? money(h.revenue_recovered_cents_month) : "…"} />
      </div>
      <Card>
        <h2 className="font-medium">Try your receptionist</h2>
        <p className="mt-1 text-sm text-slate-600">
          Call it from your browser, like a customer would. It books, takes messages and transfers exactly as on a
          real call.
        </p>
        <TalkToAI onEnded={() => setTimeout(() => void home.refetch(), 8000)} />
      </Card>
      <Card>
        <h2 className="mb-2 font-medium">{t.recentCalls}</h2>
        <Table head={[t.caller, t.outcome, t.triage, t.summary, ""]}>
          {(h?.recent_calls ?? []).map((c) => (
            <tr key={c.id}>
              <td className="px-3 py-2">{phone(c.from_e164)}</td>
              <td className="px-3 py-2"><Badge value={c.outcome} /></td>
              <td className="px-3 py-2"><Badge value={c.triage_level} /></td>
              <td className="max-w-md truncate px-3 py-2 text-slate-600">{c.summary}</td>
              <td className="px-3 py-2 text-right">
                <RowLink href={`/app/calls/${c.id}`}>{when(c.started_at ?? null, me.tenant.timezone)}</RowLink>
              </td>
            </tr>
          ))}
        </Table>
      </Card>
    </div>
  );
}
