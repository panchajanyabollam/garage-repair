"use client";

import { useQuery } from "@tanstack/react-query";
import { api, must } from "./api";

export function useContacts() {
  return useQuery({
    queryKey: ["contacts"],
    queryFn: () => must(api.GET("/v1/contacts", { params: { query: { limit: 200 } } })),
    select: (page) => new Map(page.items.map((c) => [c.id, c])),
  });
}

export function useTechs() {
  return useQuery({
    queryKey: ["technicians"],
    queryFn: () => must(api.GET("/v1/technicians", { params: { query: { limit: 200 } } })),
    select: (page) => page.items,
  });
}
