"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSession } from "@/components/session";
import { Badge, Button, Table } from "@/components/ui";
import { api, must, phone, when } from "@/lib/api";
import { useContacts } from "@/lib/hooks";

export default function CallbacksPage() {
  const { me, t } = useSession();
  const qc = useQueryClient();
  const cbs = useQuery({
    queryKey: ["callbacks"],
    queryFn: () => must(api.GET("/v1/callbacks", { params: { query: { status: "open", limit: 200 } } })),
  });
  const contacts = useContacts();
  const done = useMutation({
    mutationFn: (id: string) =>
      must(api.PATCH("/v1/callbacks/{callback_id}", { params: { path: { callback_id: id } }, body: { status: "done" } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["callbacks"] }),
  });
  const rows = [...(cbs.data?.items ?? [])].sort((a, b) => (a.due_at ?? "").localeCompare(b.due_at ?? ""));
  return (
    <div className="space-y-3">
      <h1 className="text-xl font-semibold">{t.callbacks}</h1>
      <Table head={[t.due, t.customer, t.phone, t.triage, t.reason, ""]}>
        {rows.map((cb) => {
          const c = cb.contact_id ? contacts.data?.get(cb.contact_id) : undefined;
          const tel = c?.phones?.[0];
          return (
            <tr key={cb.id}>
              <td className="px-3 py-2">{when(cb.due_at ?? null, me.tenant.timezone)}</td>
              <td className="px-3 py-2">{c?.name ?? "–"}</td>
              <td className="px-3 py-2">{tel ? <a className="text-blue-700" href={`tel:${tel}`}>{phone(tel)}</a> : "–"}</td>
              <td className="px-3 py-2"><Badge value={cb.urgency} /></td>
              <td className="px-3 py-2 text-slate-600">
                {cb.reason}
                {cb.preferred_time_text ? ` (${cb.preferred_time_text})` : ""}
              </td>
              <td className="px-3 py-2 text-right">
                <Button tone="plain" onClick={() => done.mutate(cb.id)}>
                  {t.markDone}
                </Button>
              </td>
            </tr>
          );
        })}
      </Table>
    </div>
  );
}
