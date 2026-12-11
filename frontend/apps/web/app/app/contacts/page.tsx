"use client";

import { useQuery } from "@tanstack/react-query";
import { useSession } from "@/components/session";
import { Table } from "@/components/ui";
import { api, must, phone } from "@/lib/api";

export default function ContactsPage() {
  const { t } = useSession();
  const contacts = useQuery({
    queryKey: ["contacts-list"],
    queryFn: () => must(api.GET("/v1/contacts", { params: { query: { limit: 200 } } })),
  });
  return (
    <div className="space-y-3">
      <h1 className="text-xl font-semibold">{t.contacts}</h1>
      <Table head={[t.name, t.phone, "Email", "Lang"]}>
        {(contacts.data?.items ?? []).map((c) => (
          <tr key={c.id}>
            <td className="px-3 py-2">{c.name ?? "–"}</td>
            <td className="px-3 py-2">{c.phones.map(phone).join(", ")}</td>
            <td className="px-3 py-2">{c.emails.join(", ")}</td>
            <td className="px-3 py-2">{c.language ?? "–"}</td>
          </tr>
        ))}
      </Table>
    </div>
  );
}
