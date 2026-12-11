"use client";

import { useQuery } from "@tanstack/react-query";
import { useSession } from "@/components/session";
import { Card, Table } from "@/components/ui";
import { api, must, phone } from "@/lib/api";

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
        <Table head={[t.name, "Email", "Role"]}>
          {(users.data?.items ?? []).map((u) => (
            <tr key={u.id}>
              <td className="px-3 py-2">{u.name}</td>
              <td className="px-3 py-2">{u.email}</td>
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
