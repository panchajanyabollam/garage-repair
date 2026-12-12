"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";
import { useSession } from "@/components/session";
import { Badge, Button, Card } from "@/components/ui";
import { api, money, must, phone, type Schemas, when } from "@/lib/api";

type Status = Schemas["TechStatusIn"]["status"];

export default function TechJob() {
  const { id } = useParams<{ id: string }>();
  const { me, t } = useSession();
  const qc = useQueryClient();
  const [invoice, setInvoice] = useState("");
  const job = useQuery({
    queryKey: ["tech-job", id],
    queryFn: () => must(api.GET("/v1/tech/jobs/{job_id}", { params: { path: { job_id: id } } })),
    retry: false,
  });
  const set = useMutation({
    mutationFn: (status: Status) => {
      const body: Schemas["TechStatusIn"] = { status };
      if (status === "completed" && invoice) body.invoiced_value_cents = Math.round(Number(invoice) * 100);
      return must(api.POST("/v1/tech/jobs/{job_id}/status", { params: { path: { job_id: id } }, body }));
    },
    onSuccess: (data) => {
      qc.setQueryData(["tech-job", id], data);
      void qc.invalidateQueries({ queryKey: ["tech-jobs"] });
    },
  });
  if (job.isError) return <p className="p-4 text-slate-600">{t.notFound}</p>;
  const j = job.data;
  if (!j) return <p className="p-4 text-slate-500">{t.loading}</p>;
  const attrs = Object.entries(j.attributes ?? {});
  return (
    <div className="space-y-3">
      <Card>
        <div className="flex items-center justify-between">
          <h1 className="text-lg font-semibold">{j.job_type_label ?? j.job_type}</h1>
          <Badge value={j.status} />
        </div>
        <p className="text-sm text-slate-600">{when(j.window_start ?? null, me.tenant.timezone)}</p>
        <p className="mt-2">{j.customer_name}</p>
        {j.customer_phone && (
          <a className="text-blue-700" href={`tel:${j.customer_phone}`}>
            {phone(j.customer_phone)}
          </a>
        )}
        {j.maps_url && (
          <p>
            <a className="text-blue-700" href={j.maps_url} target="_blank" rel="noreferrer">
              {t.map}
            </a>
          </p>
        )}
        {j.notes && <p className="mt-2 rounded bg-amber-50 p-2 text-sm">{j.notes}</p>}
        {attrs.length > 0 && (
          <ul className="mt-2 text-sm text-slate-600">
            {attrs.map(([k, v]) => (
              <li key={k}>
                {k.replaceAll("_", " ")}: {String(v)}
              </li>
            ))}
          </ul>
        )}
        {j.invoiced_value_cents != null && <p className="mt-2 text-sm">Invoiced {money(j.invoiced_value_cents)}</p>}
      </Card>
      {set.isError && <p className="text-sm text-red-700">{(set.error as Error).message}</p>}
      {j.status === "scheduled" && (
        <Button className="w-full py-3" onClick={() => set.mutate("dispatched")}>
          {t.enRoute}
        </Button>
      )}
      {(j.status === "scheduled" || j.status === "dispatched") && (
        <Button className="w-full py-3" tone="plain" onClick={() => set.mutate("in_progress")}>
          {t.start}
        </Button>
      )}
      {j.status !== "completed" && j.status !== "cancelled" && (
        <Card className="space-y-2">
          <label className="block text-sm">
            {t.invoice}
            <input
              aria-label={t.invoice}
              inputMode="decimal"
              className="mt-1 w-full rounded border border-slate-300 px-2 py-2"
              value={invoice}
              onChange={(e) => setInvoice(e.target.value)}
            />
          </label>
          <Button className="w-full py-3" onClick={() => set.mutate("completed")}>
            {t.complete}
          </Button>
        </Card>
      )}
    </div>
  );
}
