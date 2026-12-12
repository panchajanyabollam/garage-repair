"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSession } from "@/components/session";
import { Button, Card, Table } from "@/components/ui";
import { api, must, phone } from "@/lib/api";

/** Owners set each person's cell here. Emergencies ring on-call technicians first, then the owner. */
function PhoneCell({ userId, value, editable }: { userId: string; value: string | null; editable: boolean }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState(value ?? "");
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () =>
      must(api.PATCH("/v1/users/{user_id}", { params: { path: { user_id: userId } }, body: { phone: draft } })),
    onSuccess: (u) => {
      setError(null);
      setDraft(u.phone ?? "");
      void qc.invalidateQueries({ queryKey: ["users"] });
    },
    onError: (e) => setError(e instanceof Error ? e.message : "Could not save"),
  });
  if (!editable) return <>{value ? phone(value) : "—"}</>;
  return (
    <form
      className="flex items-center gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <input
        className="w-44 rounded-md border border-slate-300 px-2 py-1"
        type="tel"
        aria-label="Cell phone"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        placeholder="+1 312 555 0199"
      />
      <Button type="submit" tone="plain" disabled={save.isPending || draft === (value ?? "")}>
        {save.isPending ? "Saving…" : "Save"}
      </Button>
      {error && <span className="text-xs text-red-700">{error}</span>}
    </form>
  );
}

export default function SettingsPage() {
  const { me, t } = useSession();
  const oncall = useQuery({ queryKey: ["oncall"], queryFn: () => must(api.GET("/v1/oncall/current")) });
  const users = useQuery({ queryKey: ["users"], queryFn: () => must(api.GET("/v1/users", { params: { query: { limit: 200 } } })) });
  const cfg = useQuery({ queryKey: ["settings"], queryFn: () => must(api.GET("/v1/settings")) });
  const policies = (cfg.data as { policies?: Record<string, unknown> } | undefined)?.policies;
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">{t.settings}</h1>
      <Card>
        <h2 className="font-medium">{t.company}</h2>
        <p className="text-sm text-slate-600">
          {me.tenant.name} · {me.tenant.timezone} · {me.tenant.business_shape}
        </p>
      </Card>
      <Card>
        <h2 className="mb-2 font-medium">{t.oncallNow}</h2>
        <ol className="list-decimal pl-5 text-sm" data-testid="oncall-list">
          {(oncall.data?.ring_list ?? []).map((x) => (
            <li key={x.id}>
              {x.name} · {phone(x.phone)}
            </li>
          ))}
        </ol>
      </Card>
      <Card>
        <h2 className="mb-2 font-medium">{t.team}</h2>
        <p className="mb-2 text-sm text-slate-600">
          Emergency calls are put through live to the technician on call. If nobody is on call, they ring the
          owner&apos;s cell phone below. With no phone at all, the caller gets an urgent callback instead.
        </p>
        <Table head={[t.name, "Email", "Cell phone", "Role"]}>
          {(users.data?.items ?? []).map((u) => (
            <tr key={u.id}>
              <td className="px-3 py-2">{u.name}</td>
              <td className="px-3 py-2">{u.email}</td>
              <td className="px-3 py-2">
                <PhoneCell key={u.phone ?? ""} userId={u.id} value={u.phone} editable={me.role === "owner"} />
              </td>
              <td className="px-3 py-2">{u.role}</td>
            </tr>
          ))}
        </Table>
      </Card>
      {policies && (
        <Card>
          <h2 className="mb-2 font-medium">Policies</h2>
          <pre className="overflow-x-auto text-xs text-slate-600">{JSON.stringify(policies, null, 2)}</pre>
        </Card>
      )}
    </div>
  );
}
