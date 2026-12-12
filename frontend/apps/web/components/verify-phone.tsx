"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/components/ui";
import { api, must } from "@/lib/api";

/** Numbers proven by a verification call. Only these get live emergency transfers. */
export function useVerifiedPhones() {
  return useQuery({
    queryKey: ["verified-phones"],
    queryFn: () => must(api.GET("/v1/phone-verifications/verified")),
  });
}

type Pending = { id: string; phone: string };

/** "Verify": we call the number and read a 6-digit code; the owner types it here. */
export function VerifyPhone({ phone, canEdit }: { phone: string | null; canEdit: boolean }) {
  const qc = useQueryClient();
  const verified = useVerifiedPhones();
  const [pending, setPending] = useState<Pending | null>(null);
  const [code, setCode] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const call = useMutation({
    mutationFn: async () =>
      (await must(api.POST("/v1/voice/verify-phone", { body: { phone: phone ?? "" } }))) as unknown as Pending,
    onSuccess: (p) => {
      setPending(p);
      setCode("");
      setMsg("Calling now. Answer it and type the 6-digit code you hear.");
    },
    onError: (e) => setMsg(e instanceof Error ? e.message : "Could not call"),
  });
  const confirm = useMutation({
    mutationFn: () =>
      must(
        api.POST("/v1/phone-verifications/{verification_id}/confirm", {
          params: { path: { verification_id: pending?.id ?? "" } },
          body: { code },
        }),
      ),
    onSuccess: () => {
      setPending(null);
      setMsg(null);
      void qc.invalidateQueries({ queryKey: ["verified-phones"] });
    },
    onError: (e) => setMsg(e instanceof Error ? e.message : "Wrong code"),
  });
  if (!phone) return null;
  if (verified.data?.includes(phone)) {
    return <span className="text-xs font-medium text-green-700" data-testid="phone-verified">✓ Verified</span>;
  }
  if (!canEdit) return <span className="text-xs text-amber-700">Not verified</span>;
  return (
    <span className="inline-flex flex-wrap items-center gap-2 text-xs">
      <span className="text-amber-700">Not verified: emergencies won&apos;t ring it.</span>
      {pending ? (
        <form
          className="inline-flex items-center gap-1"
          onSubmit={(e) => {
            e.preventDefault();
            confirm.mutate();
          }}
        >
          <input
            className="w-24 rounded border border-slate-300 px-2 py-1"
            inputMode="numeric"
            aria-label="Verification code"
            placeholder="6-digit code"
            value={code}
            onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
          />
          <Button type="submit" tone="plain" disabled={code.length !== 6 || confirm.isPending}>
            Confirm
          </Button>
          <Button type="button" tone="plain" disabled={call.isPending} onClick={() => call.mutate()}>
            Call again
          </Button>
        </form>
      ) : (
        <Button type="button" tone="plain" disabled={call.isPending} onClick={() => call.mutate()}>
          {call.isPending ? "Calling…" : "Verify by phone call"}
        </Button>
      )}
      {msg && <span className="w-full text-slate-600">{msg}</span>}
    </span>
  );
}
