"use client";

import { useQuery } from "@tanstack/react-query";
import { useSession } from "@/components/session";
import { Card, Stat, Table } from "@/components/ui";
import { api, ApiError, money, must } from "@/lib/api";

export default function BillingPage() {
  const { t } = useSession();
  const bill = useQuery({ queryKey: ["billing"], queryFn: () => must(api.GET("/v1/billing")), retry: false });
  if ((bill.error as ApiError | null)?.status === 403) {
    return <p className="p-4 text-slate-600" data-testid="billing-denied">{t.ownerOnly}</p>;
  }
  const b = bill.data;
  if (!b) return <p className="p-4 text-slate-500">{t.loading}</p>;
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">{t.billing}</h1>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
        <Stat label={t.plan} value={b.plan?.name ?? "–"} />
        <Stat label={t.minutes} value={`${b.minutes_used}${b.plan ? ` / ${b.plan.included_minutes}` : ""}`} />
        <Stat label={t.status} value={b.status} />
      </div>
      <Card>
        <h2 className="mb-2 font-medium">{t.usage}</h2>
        <Table head={["Component", "Qty", "Cost"]}>
          {Object.entries(b.usage).map(([k, v]) => (
            <tr key={k}>
              <td className="px-3 py-2">{k}</td>
              <td className="px-3 py-2">{v.quantity}</td>
              <td className="px-3 py-2">{money(v.cost_cents)}</td>
            </tr>
          ))}
        </Table>
      </Card>
    </div>
  );
}
