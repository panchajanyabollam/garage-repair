import type { Metadata, Viewport } from "next";
import { TechShell } from "./shell";

export const metadata: Metadata = { title: "DoorDesk Tech", manifest: "/manifest.webmanifest" };
export const viewport: Viewport = { width: "device-width", initialScale: 1, themeColor: "#0f172a" };

export default function TechLayout({ children }: { children: React.ReactNode }) {
  return <TechShell>{children}</TechShell>;
}
