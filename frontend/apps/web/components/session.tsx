"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useState } from "react";
import { api, ApiError, must, type Schemas } from "@/lib/api";
import { getStoredToken, setStoredToken } from "@/lib/auth";
import { dict, type T } from "@/lib/i18n";

type Me = Schemas["MeOut"];
const Ctx = createContext<{ me: Me; t: T } | null>(null);

export function useSession() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useSession outside <Session>");
  return v;
}

/** Loads /v1/me, sends signed-out users to /login and users of the wrong app to theirs. */
export function Session({ app, children }: { app: "staff" | "tech"; children: React.ReactNode }) {
  const router = useRouter();
  const me = useQuery({
    queryKey: ["me"],
    queryFn: () => must(api.GET("/v1/me")),
    retry: false,
  });
  const err = me.error as ApiError | null;
  useEffect(() => {
    if (!getStoredToken() || (err && (err.status === 401 || err.status === 403))) router.replace("/login");
  }, [err, router]);
  useEffect(() => {
    if (!me.data) return;
    if (app === "staff" && me.data.role === "technician") router.replace("/tech");
  }, [app, me.data, router]);
  useLiveUpdates(Boolean(me.data));
  if (!me.data) return <p className="p-8 text-slate-500">Loading…</p>;
  return <Ctx.Provider value={{ me: me.data, t: dict(me.data.locale) }}>{children}</Ctx.Provider>;
}

/** Server-sent events: any change in the company refetches what's on screen. */
function useLiveUpdates(enabled: boolean) {
  const qc = useQueryClient();
  const [, setLive] = useState(false);
  useEffect(() => {
    if (!enabled) return;
    const token = getStoredToken();
    if (!token) return;
    const es = new EventSource(`/v1/events/stream?access_token=${encodeURIComponent(token)}`);
    const refresh = () => void qc.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "me" });
    for (const type of [
      "job.updated", "job.completed", "booking.created", "booking.updated", "booking.cancelled",
      "call.completed", "call.summarized", "call.analyzed", "callback.created", "transfer.failed",
    ]) {
      es.addEventListener(type, refresh);
    }
    es.onopen = () => setLive(true);
    es.onerror = () => setLive(false);
    return () => es.close();
  }, [enabled, qc]);
}

export function signOut(router: ReturnType<typeof useRouter>) {
  setStoredToken(null);
  router.replace("/login");
}
