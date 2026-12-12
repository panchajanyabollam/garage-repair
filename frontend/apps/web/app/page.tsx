import Link from "next/link";

const areas = [
  { href: "/app", label: "Customer dashboard", note: "Phase 6" },
  { href: "/tech", label: "Technician app", note: "Phase 6" },
  { href: "/admin", label: "Admin console", note: "Phase 13" },
  { href: "/signup", label: "Sign up", note: "Phase 7" },
];

export default function Home() {
  return (
    <main className="mx-auto max-w-2xl p-8">
      <h1 className="text-2xl font-semibold">{process.env.NEXT_PUBLIC_PRODUCT_NAME ?? "DoorDesk"}</h1>
      <p className="mt-2 text-slate-600">AI front office for garage door companies.</p>
      <ul className="mt-6 space-y-2">
        {areas.map((a) => (
          <li key={a.href}>
            <Link className="text-blue-700 underline" href={a.href}>
              {a.label}
            </Link>{" "}
            <span className="text-sm text-slate-500">({a.note})</span>
          </li>
        ))}
      </ul>
    </main>
  );
}
