import { describe, expect, it } from "vitest";
import { readConfig } from "./config";

describe("readConfig", () => {
  it("needs tenant key and api url", () => {
    expect(readConfig(null)).toBeNull();
    expect(readConfig({ dataset: { tenantKey: "t1" } })).toBeNull();
  });
  it("reads all attributes", () => {
    expect(readConfig({ dataset: { tenantKey: "t1", apiUrl: "https://api", greeting: "Hi" } })).toEqual({
      tenantKey: "t1",
      apiUrl: "https://api",
      greeting: "Hi",
    });
  });
});
