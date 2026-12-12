"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSession } from "@/components/session";
import { Badge, Button, Card, Table } from "@/components/ui";
import { api, money, must, type Schemas, when } from "@/lib/api";
import { useContacts, useTechs } from "@/lib/hooks";

type Job = Schemas["JobOut"];
const STATUSES = ["scheduled", "dispatched", "in_progress", "completed", "no_show"] as const;

function Editor({ job, onClose }: { job: Job; onClose: () => void }) {
  const { t } = useSession();
  const techs = useTechs();
  const qc = useQueryClient();
  const [tech, setTech] = useState(job.technician_id ?? "");
  const [notes, setNotes] = useState(job.notes ?? "");
  const [status, setStatus] = useState(job.status);
  const save = useMutation({
    mutationFn: () => {
      const body: Schemas["JobPatch"] = { notes };
      if (tech && tech !== job.technician_id) body.technician_id = tech;
      if (status !== job.status) body.status = status as Schemas["JobPatch"]["status"];
      return must(api.PATCH("/v1/jobs/{job_id}", { params: { path: { job_id: job.id } }, body }));
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["jobs"] });
      onClose();
    },
  });
  return (
    <Card className="space-y-3" >
      <div className="grid gap-3 md:grid-cols-3">
        <label className="text-sm">
          {t.technician}
          <select
            aria-label={t.technician}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1"
            value={tech}
            onChange={(e) => setTech(e.target.value)}
          >
            <option value="">{t.unassigned}</option>
            {(techs.data ?? []).map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          {t.status}
          <select
            aria-label={t.status}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1"
            value={status}
            onChange={(e) => setStatus(e.target.value)}
          >
            {[job.status, ...STATUSES.filter((s) => s !== job.status)].map((s) => (
              <option key={s} value={s}>
                {s.replaceAll("_", " ")}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          {t.notes}
          <input
            aria-label={t.notes}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
          />
        </label>
      </div>
      {save.isError && <p className="text-sm text-red-700">{(save.error as Error).message}</p>}
      <div className="flex gap-2">
        <Button onClick={() => save.mutate()} disabled={save.isPending}>
          {t.save}
        </Button>
        <Button tone="plain" onClick={onClose}>
          {t.cancel}
        </Button>
      </div>
    </Card>
  );
}

export default function JobsPage() {
  const { me, t } = useSession();
  const [editing, setEditing] = useState<string | null>(null);
  const jobs = useQuery({
    queryKey: ["jobs"],
    queryFn: () => must(api.GET("/v1/jobs", { params: { query: { limit: 200 } } })),
  });
  const contacts = useContacts();
  const techs = useTechs();
  const techName = (id: string | null | undefined) => techs.data?.find((x) => x.id === id)?.name ?? t.unassigned;
  const rows = [...(jobs.data?.items ?? [])].sort((a, b) => (a.window_start ?? "").localeCompare(b.window_start ?? ""));
  return (
    <div className="space-y-3">
      <h1 className="text-xl font-semibold">{t.jobs}</h1>
      {editing && rows.find((j) => j.id === editing) && (
        <Editor job={rows.find((j) => j.id === editing)!} onClose={() => setEditing(null)} />
      )}
      <Table head={[t.window, t.customer, "Job", t.address, t.technician, t.status, "$", ""]}>
        {rows.map((j) => {
          const c = j.contact_id ? contacts.data?.get(j.contact_id) : undefined;
          const addr = j.address as { line1?: string; city?: string } | null;
          return (
            <tr key={j.id} data-testid="job-row">
              <td className="px-3 py-2">{when(j.window_start ?? null, me.tenant.timezone)}</td>
              <td className="px-3 py-2">{c?.name ?? "–"}</td>
              <td className="px-3 py-2">{j.job_type.replaceAll("_", " ")}</td>
              <td className="px-3 py-2 text-slate-600">{[addr?.line1, addr?.city].filter(Boolean).join(", ")}</td>
              <td className="px-3 py-2" data-testid="job-tech">{techName(j.technician_id)}</td>
              <td className="px-3 py-2"><Badge value={j.status} /></td>
              <td className="px-3 py-2">{money(j.invoiced_value_cents ?? j.estimated_value_cents)}</td>
              <td className="px-3 py-2 text-right">
                <Button tone="plain" onClick={() => setEditing(j.id)}>
                  {t.edit}
                </Button>
              </td>
            </tr>
          );
        })}
      </Table>
    </div>
  );
}
