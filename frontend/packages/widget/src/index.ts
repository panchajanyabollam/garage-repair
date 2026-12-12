import { readConfig } from "./config";

/** Placeholder bootstrap. The chat UI and WebSocket client arrive in phase 11. */
export function mount(script: HTMLScriptElement | null = document.currentScript as HTMLScriptElement | null) {
  const config = readConfig(script);
  if (!config) return null;
  return config;
}

if (typeof document !== "undefined") mount();
