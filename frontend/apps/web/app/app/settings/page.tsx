"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSession } from "@/components/session";
import { VerifyPhone } from "@/components/verify-phone";
import { Button, Card, Table } from "@/components/ui";
import { api, must, phone } from "@/lib/api";
import { TimezoneOptions } from "@/lib/timezones";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
type Day = { open: boolean; open_time: string; close_time: string };

/** Opening hours decide when the AI offers booking windows and what counts as "after hours". */
function HoursCard({ editable }: { editable: boolean }) {
  const qc = useQueryClient();
  const hours = useQuery({ queryKey: ["hours"], queryFn: () => must(api.GET("/v1/business-hours")) });
  const [days, setDays] = useState<Day[] | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const loaded: Day[] = DAYS.map((_, i) => {
    const h = (hours.data ?? []).find((x) => x.weekday === i);
    return h
      ? { open: true, open_time: h.open_time.slice(0, 5), close_time: h.close_time.slice(0, 5) }
      : { open: false, open_time: "08:00", close_time: "18:00" };
  });
  const view = days ?? loaded;
  const save = useMutation({
    mutationFn: () =>
      must(
        api.PUT("/v1/business-hours", {
          body: view
            .map((d, i) => ({ weekday: i, open_time: d.open_time, close_time: d.close_time, open: d.open }))
            .filter((d) => d.open)
            .map(({ weekday, open_time, close_time }) => ({ weekday, open_time, close_time })),
        }),
      ),
    onSuccess: () => {
      setDays(null);
      setMsg("Saved");
      void qc.invalidateQueries({ queryKey: ["hours"] });
    },
    onError: (e) => setMsg(e instanceof Error ? e.message : "Could not save"),
  });
  const update = (i: number, patch: Partial<Day>) => setDays(view.map((d, j) => (j === i ? { ...d, ...patch } : d)));
  return (
    <Card>
      <h2 className="mb-1 font-medium">Opening hours</h2>
      <p className="mb-2 text-sm text-slate-600">The AI books visits inside these hours. Outside them it follows your after-hours rules.</p>
      <div className="space-y-1 text-sm" data-testid="hours">
        {view.map((d, i) => (
          <div key={DAYS[i]} className="flex items-center gap-2">
            <label className="flex w-20 items-center gap-1">
              <input type="checkbox" disabled={!editable} checked={d.open} onChange={(e) => update(i, { open: e.target.checked })} />
              {DAYS[i]}
            </label>
            {d.open ? (
              <>
                <input type="time" disabled={!editable} className="rounded border border-slate-300 px-1" value={d.open_time} onChange={(e) => update(i, { open_time: e.target.value })} />
                <span>to</span>
                <input type="time" disabled={!editable} className="rounded border border-slate-300 px-1" value={d.close_time} onChange={(e) => update(i, { close_time: e.target.value })} />
              </>
            ) : (
              <span className="text-slate-500">Closed</span>
            )}
          </div>
        ))}
      </div>
      {editable && (
        <div className="mt-3 flex items-center gap-2">
          <Button tone="plain" disabled={save.isPending || days === null} onClick={() => save.mutate()}>
            {save.isPending ? "Saving…" : "Save hours"}
          </Button>
          {msg && <span className="text-xs text-slate-600">{msg}</span>}
        </div>
      )}
    </Card>
  );
}

function TimezoneSelect({ current, editable }: { current: string; editable: boolean }) {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (timezone: string) => must(api.PATCH("/v1/settings", { body: { settings: {}, policies: {}, timezone } })),
    onSuccess: () => {
      setError(null);
      void qc.invalidateQueries();
    },
    onError: (e) => setError(e instanceof Error ? e.message : "Could not save"),
  });
  return (
    <label className="mt-2 block text-sm">
      Time zone{" "}
      <select
        className="rounded-md border border-slate-300 px-2 py-1"
        value={current}
        disabled={!editable || save.isPending}
        onChange={(e) => save.mutate(e.target.value)}
      >
        <TimezoneOptions current={current} />
      </select>
      {error && <span className="ml-2 text-xs text-red-700">{error}</span>}
    </label>
  );
}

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
          {me.tenant.name} · {me.tenant.business_shape}
        </p>
        <TimezoneSelect current={me.tenant.timezone} editable={me.role === "owner"} />
      </Card>
      <HoursCard editable={me.role === "owner"} />
      <Card>
        <h2 className="mb-2 font-medium">{t.oncallNow}</h2>
        <ol className="list-decimal pl-5 text-sm" data-testid="oncall-list">
          {(oncall.data?.ring_list ?? []).map((x) => (
            <li key={x.id}>
              {x.name} · {phone(x.phone)} <VerifyPhone phone={x.phone} canEdit={me.role !== "technician"} />
            </li>
          ))}
        </ol>
      </Card>
      <Card>
        <h2 className="mb-2 font-medium">{t.team}</h2>
        <p className="mb-2 text-sm text-slate-600">
          Emergency calls are put through live to the technician on call. If nobody is on call, they ring the
          owner&apos;s cell phone below. Only verified numbers are rung: add a US cell, click &quot;Verify by
          phone call&quot;, answer, and type the code you hear. With no verified number, the caller gets an urgent
          callback instead.
        </p>
        <Table head={[t.name, "Email", "Cell phone", "Role"]}>
          {(users.data?.items ?? []).map((u) => (
            <tr key={u.id}>
              <td className="px-3 py-2">{u.name}</td>
              <td className="px-3 py-2">{u.email}</td>
              <td className="px-3 py-2">
                <PhoneCell key={u.phone ?? ""} userId={u.id} value={u.phone} editable={me.role === "owner"} />
                <div className="mt-1">
                  <VerifyPhone phone={u.phone} canEdit={me.role !== "technician"} />
                </div>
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
