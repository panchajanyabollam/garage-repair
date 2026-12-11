"use client";

import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useSession } from "@/components/session";
import { Badge, Card } from "@/components/ui";
import { api, must, phone, when } from "@/lib/api";

type Turn = { role?: string; content?: string; text?: string };

export default function CallPage() {
  const { id } = useParams<{ id: string }>();
  const { me, t } = useSession();
  const call = useQuery({
    queryKey: ["call", id],
    queryFn: () => must(api.GET("/v1/calls/{call_id}", { params: { path: { call_id: id } } })),
    retry: false,
  });
  const rec = useQuery({
    queryKey: ["recording", id],
    enabled: Boolean(call.data?.has_recording),
    staleTime: 240_000, // links live 5 minutes
    queryFn: () => must(api.GET("/v1/calls/{call_id}/recording", { params: { path: { call_id: id } } })),
  });
  if (call.isError) return <p className="p-4 text-slate-600">{t.notFound}</p>;
  const c = call.data;
  if (!c) return <p className="p-4 text-slate-500">{t.loading}</p>;
  const turns = (c.transcript ?? []) as Turn[];
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-semibold">{phone(c.from_e164)}</h1>
        <Badge value={c.outcome} />
        <Badge value={c.triage_level} />
        <span className="text-sm text-slate-500">{when(c.started_at ?? null, me.tenant.timezone)}</span>
        {c.from_e164 && (
          <a className="ml-auto rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm" href={`tel:${c.from_e164}`}>
            {t.callBack}
          </a>
        )}
      </div>
      <Card>
        <h2 className="font-medium">{t.summary}</h2>
        <p className="mt-1 text-slate-700" data-testid="call-summary">{c.summary ?? "–"}</p>
      </Card>
      <Card>
        <h2 className="font-medium">{t.recording}</h2>
        {c.has_recording ? (
          rec.data ? (
            <audio controls preload="metadata" src={rec.data.url} className="mt-2 w-full" data-testid="call-audio" />
          ) : (
            <p className="text-sm text-slate-500">{t.loading}</p>
          )
        ) : (
          <p className="text-sm text-slate-500">{t.noRecording}</p>
        )}
      </Card>
      <Card>
        <h2 className="font-medium">{t.transcript}</h2>
        <ol className="mt-2 space-y-2" data-testid="call-transcript">
          {turns.map((turn, i) => (
            <li key={i} className={turn.role === "agent" ? "text-slate-700" : "font-medium"}>
              <span className="mr-2 text-xs uppercase text-slate-400">{turn.role === "agent" ? "AI" : t.caller}</span>
              {turn.content ?? turn.text}
            </li>
          ))}
        </ol>
      </Card>
    </div>
  );
}
