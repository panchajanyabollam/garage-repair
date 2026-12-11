export type WidgetConfig = { tenantKey: string; apiUrl: string; greeting?: string };

/** Reads config from the embedding <script data-tenant-key data-api-url> tag. */
export function readConfig(el: { dataset: Record<string, string | undefined> } | null): WidgetConfig | null {
  const tenantKey = el?.dataset.tenantKey;
  const apiUrl = el?.dataset.apiUrl;
  if (!tenantKey || !apiUrl) return null;
  return { tenantKey, apiUrl, greeting: el.dataset.greeting };
}
