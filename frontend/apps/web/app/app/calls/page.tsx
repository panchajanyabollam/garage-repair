"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useSession } from "@/components/session";
import { Badge, Empty, RowLink, Table } from "@/components/ui";
import { api, must, phone, when } from "@/lib/api";

const OUTCOMES = ["", "booked", "callback", "transferred", "transfer_failed", "info", "spam"];

export default function CallsPage() {
  const { me, t } = useSession();
  const [outcome, setOutcome] = useState("");
  const calls = useQuery({
    queryKey: ["calls", outcome],
    queryFn: () => must(api.GET("/v1/calls", { params: { query: { limit: 100, outcome: outcome || undefined } } })),
  });
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <h1 className="text-xl font-semibold">{t.calls}</h1>
        <select
          aria-label="Filter by outcome"
          className="ml-auto rounded border border-slate-300 px-2 py-1 text-sm"
          value={outcome}
          onChange={(e) => setOutcome(e.target.value)}
        >
          {OUTCOMES.map((o) => (
            <option key={o} value={o}>
              {o ? o.replaceAll("_", " ") : "All outcomes"}
            </option>
          ))}
        </select>
      </div>
      <Table head={[t.caller, "", t.outcome, t.triage, t.duration, t.summary]}>
        {(calls.data?.items ?? []).map((c) => (
          <tr key={c.id} data-testid="call-row">
            <td className="px-3 py-2">
              <RowLink href={`/app/calls/${c.id}`}>{phone(c.from_e164)}</RowLink>
            </td>
            <td className="px-3 py-2 text-slate-500">{when(c.started_at ?? null, me.tenant.timezone)}</td>
            <td className="px-3 py-2"><Badge value={c.outcome} /></td>
            <td className="px-3 py-2"><Badge value={c.triage_level} /></td>
            <td className="px-3 py-2">{c.duration_s ? `${Math.round(c.duration_s / 60)} min` : "–"}</td>
            <td className="max-w-md truncate px-3 py-2 text-slate-600">{c.summary}</td>
          </tr>
        ))}
      </Table>
      {calls.data && calls.data.items.length === 0 && <Empty>No calls yet.</Empty>}
    </div>
  );
}
