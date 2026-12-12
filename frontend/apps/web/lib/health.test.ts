import { describe, expect, it } from "vitest";
import { webHealth } from "./health";

describe("webHealth", () => {
  it("reports ok with defaults", () => {
    expect(webHealth({})).toEqual({ status: "ok", service: "web", version: "dev", product: "DoorDesk" });
  });
  it("uses the build sha when set", () => {
    expect(webHealth({ GIT_SHA: "abc123" }).version).toBe("abc123");
  });
});
