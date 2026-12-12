"use client";

// "Talk to your AI": a browser call to the company's own receptionist (BUILD_SPEC 9.7).
// The API creates the web call server-side (POST /v1/voice/web-call, Retell v3) and returns
// connection details; Retell's browser SDK joins it. Needs the microphone, no phone.
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui";
import { api, must } from "@/lib/api";

type Status = "idle" | "connecting" | "live" | "ended" | "error";

interface WebCall {
  call_id: string;
  access_token: string;
  transport?: "gateway" | "livekit";
  ice_servers?: RTCIceServer[];
}

interface Client {
  on(event: string, fn: (arg?: unknown) => void): unknown;
  startCall(cfg: Record<string, unknown>): Promise<void>;
  stopCall(): void;
}

export function TalkToAI({ onEnded }: { onEnded?: () => void }) {
  const [status, setStatus] = useState<Status>("idle");
  const [error, setError] = useState<string | null>(null);
  const client = useRef<Client | null>(null);

  useEffect(() => () => client.current?.stopCall(), []);

  async function start() {
    setError(null);
    setStatus("connecting");
    try {
      const call = (await must(api.POST("/v1/voice/web-call", {}))) as unknown as WebCall;
      const { RetellWebClient } = await import("retell-client-js-sdk"); // browser-only
      const c = new RetellWebClient() as unknown as Client;
      c.on("call_started", () => setStatus("live"));
      c.on("call_ended", () => {
        setStatus("ended");
        onEnded?.();
      });
      c.on("error", (e) => {
        setError(String(e ?? "call failed"));
        setStatus("error");
        c.stopCall();
      });
      client.current = c;
      await c.startCall({
        callId: call.call_id,
        accessToken: call.access_token,
        transport: call.transport ?? "gateway",
        iceServers: call.ice_servers ?? [],
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setStatus("error");
    }
  }

  const busy = status === "connecting" || status === "live";
  return (
    <div className="mt-3">
      {busy ? (
        <Button onClick={() => client.current?.stopCall()}>End call</Button>
      ) : (
        <Button onClick={start}>Talk to your AI</Button>
      )}
      <p className="mt-2 text-sm text-slate-600" aria-live="polite">
        {status === "connecting" && "Connecting… allow the microphone if your browser asks."}
        {status === "live" && "You're live. Talk as a customer would, for example: my garage door spring broke."}
        {status === "ended" && "Call ended. The checklist updates in a moment."}
        {status === "idle" && "Uses your computer's microphone. No phone needed."}
      </p>
      {error && <p className="mt-1 text-sm text-red-700">Couldn&apos;t start the call: {error}</p>}
    </div>
  );
}
