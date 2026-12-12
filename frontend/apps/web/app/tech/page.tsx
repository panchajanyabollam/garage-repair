"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useSession } from "@/components/session";
import { Badge, Card, Empty } from "@/components/ui";
import { api, must, phone, when } from "@/lib/api";

export default function TechHome() {
  const { me, t } = useSession();
  const qc = useQueryClient();
  const isTech = me.role === "technician" || Boolean(me.technician_id);
  const jobs = useQuery({ queryKey: ["tech-jobs"], enabled: isTech, queryFn: () => must(api.GET("/v1/tech/jobs")) });
  const oncall = useQuery({ queryKey: ["tech-oncall"], enabled: isTech, queryFn: () => must(api.GET("/v1/tech/oncall")) });
  const transfers = useQuery({
    queryKey: ["tech-transfers"],
    enabled: isTech,
    queryFn: () => must(api.GET("/v1/tech/transfers")),
  });
  const toggle = useMutation({
    mutationFn: (on: boolean) => must(api.POST("/v1/tech/oncall", { body: { on } })),
    onSuccess: (data) => qc.setQueryData(["tech-oncall"], data),
  });
  if (!isTech) return <Empty>This app is for technicians.</Empty>;
  const on = oncall.data?.on_call ?? false;
  return (
    <div className="space-y-3">
      <Card className="flex items-center justify-between">
        <span className="font-medium">{on ? t.onCall : t.offCall}</span>
        <button
          role="switch"
          aria-checked={on}
          aria-label={t.onCall}
          onClick={() => toggle.mutate(!on)}
          className={`h-7 w-12 rounded-full transition ${on ? "bg-emerald-600" : "bg-slate-300"}`}
        >
          <span className={`block h-6 w-6 rounded-full bg-white shadow transition ${on ? "translate-x-5" : "translate-x-0.5"}`} />
        </button>
      </Card>
      <h1 className="pt-2 text-lg font-semibold">{t.myJobs}</h1>
      {jobs.data?.length === 0 && <Empty>{t.noJobs}</Empty>}
      {(jobs.data ?? []).map((j) => (
        <Link key={j.id} href={`/tech/jobs/${j.id}`} className="block" data-testid="tech-job">
          <Card>
            <div className="flex items-center justify-between">
              <span className="font-medium">{j.job_type_label ?? j.job_type}</span>
              <Badge value={j.status} />
            </div>
            <div className="mt-1 text-sm text-slate-600">{when(j.window_start ?? null, me.tenant.timezone)}</div>
            <div className="text-sm">
              {j.customer_name} · {phone(j.customer_phone)}
            </div>
          </Card>
        </Link>
      ))}
      {(transfers.data?.length ?? 0) > 0 && (
        <>
          <h2 className="pt-2 font-semibold">{t.recentTransfers}</h2>
          {transfers.data!.map((x) => (
            <Card key={x.call_id}>
              <div className="flex justify-between text-sm">
                <span>{phone(x.caller)}</span>
                <Badge value={x.status} />
              </div>
              <p className="mt-1 text-sm text-slate-600">{x.summary}</p>
            </Card>
          ))}
        </>
      )}
    </div>
  );
}
