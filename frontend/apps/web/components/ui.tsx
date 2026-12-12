import Link from "next/link";

export function Card({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <section className={`rounded-lg border border-slate-200 bg-white p-4 ${className}`}>{children}</section>;
}

export function Stat({ label, value, tone }: { label: string; value: React.ReactNode; tone?: "alert" }) {
  return (
    <Card>
      <div className="text-sm text-slate-500">{label}</div>
      <div className={`mt-1 text-2xl font-semibold ${tone === "alert" ? "text-red-700" : ""}`}>{value}</div>
    </Card>
  );
}

const TONES: Record<string, string> = {
  safety: "bg-red-100 text-red-800",
  urgent: "bg-amber-100 text-amber-800",
  transfer_failed: "bg-red-100 text-red-800",
  booked: "bg-emerald-100 text-emerald-800",
  completed: "bg-emerald-100 text-emerald-800",
  transferred: "bg-sky-100 text-sky-800",
  in_progress: "bg-sky-100 text-sky-800",
  dispatched: "bg-sky-100 text-sky-800",
};

export function Badge({ value }: { value: string | null | undefined }) {
  if (!value) return <span className="text-slate-400">–</span>;
  return (
    <span className={`rounded px-2 py-0.5 text-xs font-medium ${TONES[value] ?? "bg-slate-100 text-slate-700"}`}>
      {value.replaceAll("_", " ")}
    </span>
  );
}

export function Table({ head, children }: { head: React.ReactNode[]; children: React.ReactNode }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
      <table className="w-full text-left text-sm">
        <thead className="bg-slate-50 text-slate-600">
          <tr>
            {head.map((h, i) => (
              <th key={i} className="px-3 py-2 font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">{children}</tbody>
      </table>
    </div>
  );
}

export function RowLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <Link className="text-blue-700 hover:underline" href={href}>
      {children}
    </Link>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="p-4 text-sm text-slate-500">{children}</p>;
}

export function Button(props: React.ButtonHTMLAttributes<HTMLButtonElement> & { tone?: "primary" | "plain" }) {
  const { tone = "primary", className = "", ...rest } = props;
  const style =
    tone === "primary"
      ? "bg-slate-900 text-white hover:bg-slate-700 disabled:bg-slate-400"
      : "border border-slate-300 bg-white hover:bg-slate-50";
  return <button {...rest} className={`rounded-md px-3 py-1.5 text-sm font-medium ${style} ${className}`} />;
}
