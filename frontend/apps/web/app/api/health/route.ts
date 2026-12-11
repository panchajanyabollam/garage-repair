import { NextResponse } from "next/server";
import { webHealth } from "@/lib/health";

export const dynamic = "force-dynamic";

export function GET() {
  return NextResponse.json(webHealth());
}
