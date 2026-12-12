"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useSession } from "@/components/session";
import { Button, Card, Stat, Table } from "@/components/ui";
import { api, ApiError, money, must } from "@/lib/api";

export default function BillingPage() {
  const { t } = useSession();
  const bill = useQuery({ queryKey: ["billing"], queryFn: () => must(api.GET("/v1/billing")), retry: false });
  const portal = useMutation({
    mutationFn: () => must(api.POST("/v1/billing/portal")),
    onSuccess: ({ url }) => window.location.assign(url),
  });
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
        <Stat label={t.status} value={b.billing_status === "none" ? b.status : `${b.status} · ${b.billing_status}`} />
      </div>
      {b.billing_status === "past_due" && b.grace_until && (
        <Card className="border-amber-300 bg-amber-50">
          Your last payment failed. Update your card before {new Date(b.grace_until).toLocaleDateString()} to
          keep full service (calls are still answered after that, but only messages are taken).
        </Card>
      )}
      {b.stripe_customer && (
        <Button tone="plain" onClick={() => portal.mutate()} disabled={portal.isPending}>
          Manage plan and payment
        </Button>
      )}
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
