"use client";

// Self-serve signup (BUILD_SPEC 13): account -> company -> plan -> number + call forwarding -> test call -> live.
// Resumable: everything shown comes from GET /v1/onboarding, so leaving and coming back picks up where you were.
import { CreateOrganization, SignUp, useAuth, useOrganization, useUser } from "@clerk/nextjs";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { TalkToAI } from "@/components/talk-to-ai";
import { Badge, Button, Card } from "@/components/ui";
import { api, ApiError, must, phone, type Schemas } from "@/lib/api";
import { defaultTimezone, TimezoneOptions } from "@/lib/timezones";
import { getStoredToken, setStoredToken } from "@/lib/auth";
import { clerkEnabled } from "@/lib/clerk";

type State = Schemas["OnboardingOut"];
type SignupBody = Schemas["SignupIn"];

export default function SignupPage() {
  return (
    <main className="mx-auto max-w-3xl p-6 sm:p-8">
      <h1 className="text-2xl font-semibold">Set up your AI receptionist</h1>
      <p className="mt-1 text-sm text-slate-500">About 30 minutes. You can leave and come back any time.</p>
      <Suspense fallback={<p className="mt-6 text-slate-500">Loading…</p>}>
        <Flow />
      </Suspense>
    </main>
  );
}

function Flow() {
  const state = useQuery({
    queryKey: ["onboarding"],
    queryFn: () => must(api.GET("/v1/onboarding")),
    retry: false,
    refetchInterval: (q) => (q.state.data && !q.state.data.live ? 5000 : false),
  });
  const status = (state.error as ApiError | null)?.status;
  if (state.isLoading) return <p className="mt-6 text-slate-500">Loading…</p>;
  if (state.data) return <Wizard state={state.data} />;
  if (clerkEnabled) return <ClerkStart noCompany={status === 403} />;
  return <CompanyForm />;
}

// --- step 1: account (Clerk sign-up + organization) or dev signup ---------------------------------

function ClerkStart({ noCompany }: { noCompany: boolean }) {
  const { isSignedIn } = useAuth();
  const { organization } = useOrganization();
  const { user } = useUser();
  if (!isSignedIn) {
    return (
      <div className="mt-6">
        <SignUp routing="hash" signInUrl="/login" forceRedirectUrl="/signup" />
      </div>
    );
  }
  if (!organization) {
    return (
      <div className="mt-6">
        <p className="mb-3 text-sm text-slate-600">Name your company. You can invite your team later.</p>
        <CreateOrganization routing="hash" afterCreateOrganizationUrl="/signup" skipInvitationScreen />
      </div>
    );
  }
  return (
    <CompanyForm
      clerk
      defaults={{
        company_name: organization.name,
        owner_name: user?.fullName ?? "",
        owner_email: user?.primaryEmailAddress?.emailAddress ?? "",
      }}
      note={noCompany ? undefined : "Signed in."}
    />
  );
}

function CompanyForm({
  clerk = false,
  defaults = {},
  note,
}: {
  clerk?: boolean;
  defaults?: Partial<SignupBody>;
  note?: string;
}) {
  const qc = useQueryClient();
  const [form, setForm] = useState<SignupBody>({
    company_name: defaults.company_name ?? "",
    owner_name: defaults.owner_name ?? "",
    owner_email: defaults.owner_email ?? "",
    business_phone: "",
    owner_phone: "",
    business_shape: "team",
    timezone: defaultTimezone(),
    languages: ["en"],
  });
  const [error, setError] = useState<string | null>(null);
  const submit = useMutation({
    mutationFn: async () => {
      const out = clerk
        ? await must(api.POST("/v1/signup", { body: form }))
        : await must(api.POST("/v1/dev/signup", { body: form }));
      if (out.token) setStoredToken(out.token);
      return out;
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["onboarding"] }),
    onError: (e) => setError(e instanceof Error ? e.message : "Something went wrong"),
  });
  const set = (k: keyof SignupBody) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm({ ...form, [k]: e.target.value });
  const input = "mt-1 w-full rounded-md border border-slate-300 px-3 py-2";
  return (
    <Card className="mt-6">
      <h2 className="font-medium">Your company</h2>
      {note && <p className="text-sm text-slate-500">{note}</p>}
      {!clerk && getStoredToken() && (
        <p className="mt-1 text-sm text-slate-500">Starting a new company signs you out of the current one.</p>
      )}
      <form
        className="mt-4 grid gap-4 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          setError(null);
          submit.mutate();
        }}
      >
        <label className="text-sm">
          Company name
          <input className={input} required minLength={2} value={form.company_name} onChange={set("company_name")} />
        </label>
        <label className="text-sm">
          Business phone (the number customers call today)
          <input className={input} value={form.business_phone ?? ""} onChange={set("business_phone")} placeholder="(312) 555-0100" />
        </label>
        <label className="text-sm">
          Your name
          <input className={input} required value={form.owner_name} onChange={set("owner_name")} />
        </label>
        <label className="text-sm">
          Your email
          <input className={input} type="email" value={form.owner_email ?? ""} onChange={set("owner_email")} />
        </label>
        <label className="text-sm">
          Your cell phone (emergency callers are put through to you)
          <input
            className={input}
            type="tel"
            value={form.owner_phone ?? ""}
            onChange={set("owner_phone")}
            placeholder="(312) 555-0199, or +91 98765 43210"
          />
        </label>
        <label className="text-sm">
          Who does the jobs?
          <select className={input} value={form.business_shape} onChange={set("business_shape")}>
            <option value="solo">It&apos;s just me</option>
            <option value="team">I have technicians</option>
          </select>
        </label>
        <label className="text-sm">
          Business time zone (where your customers are)
          <select className={input} value={form.timezone} onChange={set("timezone")}>
            <TimezoneOptions />
          </select>
        </label>
        <div className="sm:col-span-2">
          <Button type="submit" disabled={submit.isPending}>
            {submit.isPending ? "Creating…" : "Create my receptionist"}
          </Button>
          {error && <p className="mt-2 text-sm text-red-700">{error}</p>}
        </div>
      </form>
    </Card>
  );
}

// --- the wizard once the company exists -------------------------------------------------------------

function Wizard({ state }: { state: State }) {
  const router = useRouter();
  const done = new Set(state.completed);
  return (
    <div className="mt-6 space-y-4">
      <p className="text-sm text-slate-600">
        Your dashboard (calls, jobs, settings) is open any time, even before setup is finished:{" "}
        <a className="font-medium text-slate-900 underline" href="/app">
          open the dashboard
        </a>
        . Come back here at /signup to finish setup.
      </p>
      <Checklist state={state} />
      {state.live ? (
        <Card>
          <h2 className="font-medium">You&apos;re live 🎉</h2>
          <p className="mt-1 text-sm text-slate-600">Every call to {phone(state.number)} is answered now.</p>
          <Button className="mt-3" onClick={() => router.push("/app")}>
            Open the dashboard
          </Button>
          <TalkToAI />
        </Card>
      ) : (
        <>
          <PlanStep state={state} done={done.has("plan")} />
          <NumberStep state={state} />
          <TestStep state={state} />
        </>
      )}
    </div>
  );
}

const STATUS_TEXT: Record<string, string> = {
  done: "done",
  skipped: "skipped",
  waiting: "waiting",
  running: "working",
  pending: "queued",
  failed: "failed",
};

function Checklist({ state }: { state: State }) {
  const qc = useQueryClient();
  const retry = useMutation({
    mutationFn: () => must(api.POST("/v1/onboarding/provisioning/retry")),
    onSuccess: (s) => qc.setQueryData(["onboarding"], s),
  });
  const failed = state.checklist.some((s) => s.status === "failed");
  return (
    <Card>
      <div className="flex items-center justify-between">
        <h2 className="font-medium">Go-live checklist</h2>
        <Button tone="plain" onClick={() => retry.mutate()} disabled={retry.isPending}>
          {failed ? "Retry" : "Check again"}
        </Button>
      </div>
      <ol className="mt-3 space-y-2" aria-label="Go-live checklist">
        {state.checklist.map((s) => (
          <li key={s.step} data-step={s.step} className="flex items-start justify-between gap-4 text-sm">
            <div>
              <span className={s.blocking ? "" : "text-slate-500"}>{s.label}</span>
              {s.note && <p className="text-xs text-slate-500">{s.note}</p>}
              {s.error && <p className="text-xs text-red-700">{s.error}</p>}
            </div>
            <Badge value={STATUS_TEXT[s.status] ?? s.status} />
          </li>
        ))}
      </ol>
    </Card>
  );
}

function PlanStep({ state, done }: { state: State; done: boolean }) {
  const qc = useQueryClient();
  const params = useSearchParams();
  const plans = useQuery({ queryKey: ["plans"], queryFn: () => must(api.GET("/v1/plans")) });
  const choose = useMutation({
    mutationFn: async (code: string) => {
      const { url } = await must(api.POST("/v1/billing/checkout", { body: { plan_code: code } }));
      if (url.startsWith("https://checkout.fake/")) {
        // stand-in billing (local/CI): finish "checkout" here instead of visiting Stripe
        return must(api.POST("/v1/dev/billing/complete-checkout"));
      }
      window.location.assign(url);
      return null;
    },
    onSuccess: (s) => {
      if (s) qc.setQueryData(["onboarding"], s);
    },
  });
  if (done) {
    return (
      <Card>
        <h2 className="font-medium">Plan</h2>
        <p className="mt-1 text-sm text-slate-600">
          {state.billing_status === "trialing" ? "Free trial active" : `Billing: ${state.billing_status}`}
          {state.trial_ends_at && ` until ${new Date(state.trial_ends_at).toLocaleDateString()}`}.
        </p>
      </Card>
    );
  }
  return (
    <Card>
      <h2 className="font-medium">Choose a plan</h2>
      {params.get("checkout") === "success" && (
        <p className="mt-1 text-sm text-slate-600">Payment received. Confirming with Stripe…</p>
      )}
      <div className="mt-3 grid gap-3 sm:grid-cols-3">
        {(plans.data ?? []).map((p) => (
          <div key={p.code} className="rounded-md border border-slate-200 p-3">
            <h3 className="font-medium">{p.name}</h3>
            <p className="text-sm text-slate-500">{p.included_minutes} minutes included</p>
            <Button className="mt-3" onClick={() => choose.mutate(p.code)} disabled={choose.isPending}>
              Start free trial
            </Button>
          </div>
        ))}
      </div>
      {choose.error && <p className="mt-2 text-sm text-red-700">{(choose.error as Error).message}</p>}
    </Card>
  );
}

function NumberStep({ state }: { state: State }) {
  const qc = useQueryClient();
  const save = useMutation({
    mutationFn: (carrier: string) => must(api.POST("/v1/onboarding/steps/{key}", { params: { path: { key: "number" } }, body: { data: { carrier } } })),
    onSuccess: (s) => qc.setQueryData(["onboarding"], s),
  });
  const f = state.forwarding;
  return (
    <Card>
      <h2 className="font-medium">Your DoorDesk number</h2>
      {!state.number ? (
        <p className="mt-1 text-sm text-slate-600">We get you a local number as soon as your plan is set.</p>
      ) : (
        <>
          <p className="mt-1 text-lg font-semibold" data-testid="dd-number">
            {phone(state.number)}
          </p>
          <p className="mt-1 text-sm text-slate-600">
            Keep your existing number: forward its calls here. Who is your phone provider?
          </p>
          <select
            aria-label="Phone provider"
            className="mt-2 rounded-md border border-slate-300 px-3 py-2"
            value={state.carrier ?? ""}
            onChange={(e) => e.target.value && save.mutate(e.target.value)}
          >
            <option value="">Choose…</option>
            {state.carriers.map((c) => (
              <option key={c.key} value={c.key}>
                {c.name}
              </option>
            ))}
          </select>
          {f && (
            <div className="mt-3 rounded-md bg-slate-50 p-3 text-sm" data-testid="forwarding">
              {f.kind === "codes" ? (
                <ul className="space-y-1">
                  <li>Forward every call: dial <code className="font-semibold">{f.all}</code></li>
                  <li>Only when you don&apos;t answer: <code className="font-semibold">{f.no_answer}</code></li>
                  <li>Only when you&apos;re busy: <code className="font-semibold">{f.busy}</code></li>
                  <li className="text-slate-500">Turn forwarding off: <code>{f.cancel_all}</code></li>
                </ul>
              ) : (
                <p>{f.steps}</p>
              )}
              <p className="mt-2 text-xs text-slate-500">Codes can differ by plan; your carrier can confirm.</p>
            </div>
          )}
        </>
      )}
    </Card>
  );
}

function TestStep({ state }: { state: State }) {
  const qc = useQueryClient();
  const step = state.checklist.find((s) => s.step === "test_call");
  const agentReady = state.checklist.find((s) => s.step === "voice_agents")?.status === "done";
  const refresh = () => {
    // the call is recorded when Retell reports it ended: check a few times
    for (const ms of [3000, 8000, 15000]) setTimeout(() => void qc.invalidateQueries({ queryKey: ["onboarding"] }), ms);
  };
  return (
    <Card>
      <h2 className="font-medium">Test call</h2>
      <p className="mt-1 text-sm text-slate-600">
        {state.number
          ? `Call ${phone(state.number)} from your cell, or talk to it here in your browser. Ask for a spring repair. When the call ends, the checklist updates by itself.`
          : "Once your number is ready, call it to hear your receptionist, or talk to it here in your browser."}
      </p>
      {agentReady && <TalkToAI onEnded={refresh} />}
      {step?.status === "done" && <p className="mt-2 text-sm text-emerald-700">Test call received.</p>}
    </Card>
  );
}
