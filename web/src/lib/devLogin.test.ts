import { describe, expect, it } from "vitest";

import { devLoginAllowed } from "./devLogin";

describe("devLoginAllowed", () => {
  it("is enabled only in development on a loopback host", () => {
    expect(devLoginAllowed("development", "localhost")).toBe(true);
    expect(devLoginAllowed("development", "127.0.0.1")).toBe(true);
    expect(devLoginAllowed("development", "::1")).toBe(true);
  });

  it("is disabled in a production build even on localhost", () => {
    expect(devLoginAllowed("production", "localhost")).toBe(false);
    expect(devLoginAllowed("production", "127.0.0.1")).toBe(false);
    expect(devLoginAllowed(undefined, "localhost")).toBe(false);
  });

  it("is disabled for a non-loopback hostname in development", () => {
    expect(devLoginAllowed("development", "impactagent.example")).toBe(false);
    expect(devLoginAllowed("development", "192.168.1.20")).toBe(false);
    expect(devLoginAllowed("development", "")).toBe(false);
  });
});
