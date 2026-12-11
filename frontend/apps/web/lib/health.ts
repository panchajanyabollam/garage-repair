export type WebHealth = { status: "ok"; service: "web"; version: string; product: string };

export function webHealth(env: Record<string, string | undefined> = process.env): WebHealth {
  return {
    status: "ok",
    service: "web",
    version: env.GIT_SHA ?? "dev",
    product: env.NEXT_PUBLIC_PRODUCT_NAME ?? "DoorDesk",
  };
}
