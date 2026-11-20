import { afterEach, describe, expect, it, vi } from "vitest";

import { putToPresigned } from "./hash";

class FakeXHR {
  static instances: FakeXHR[] = [];
  upload: { onprogress: ((event: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = {
    onprogress: null,
  };
  status = 200;
  headers: Array<[string, string]> = [];
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;

  constructor() {
    FakeXHR.instances.push(this);
  }

  open(): void {
    // no-op
  }

  setRequestHeader(key: string, value: string): void {
    this.headers.push([key, value]);
  }

  send(): void {
    this.upload.onprogress?.({ lengthComputable: true, loaded: 1, total: 1 });
    this.onload?.();
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  FakeXHR.instances = [];
});

describe("putToPresigned", () => {
  it("sets every header exactly once when the API already sends Content-Type", async () => {
    vi.stubGlobal("XMLHttpRequest", FakeXHR);
    const file = new File([new Uint8Array([1, 2, 3])], "a.dem.bz2");
    const progress: number[] = [];
    await putToPresigned("http://r2.example/put", file, {
      "Content-Type": "application/octet-stream",
    }, (fraction) => progress.push(fraction));
    const headers = FakeXHR.instances[0].headers;
    expect(headers.filter(([key]) => key.toLowerCase() === "content-type")).toHaveLength(1);
    expect(headers).toHaveLength(1);
    expect(progress).toEqual([1]);
  });

  it("defaults Content-Type once when the API sends no headers", async () => {
    vi.stubGlobal("XMLHttpRequest", FakeXHR);
    await putToPresigned("http://r2.example/put", new File([new Uint8Array([1])], "a.dem"));
    const headers = FakeXHR.instances[0].headers;
    expect(headers).toEqual([["content-type", "application/octet-stream"]]);
  });

  it("rejects when the storage answers with an error", async () => {
    vi.stubGlobal("XMLHttpRequest", class extends FakeXHR {
      constructor() {
        super();
        this.status = 403;
      }
    });
    await expect(putToPresigned("http://r2.example/put", new File([new Uint8Array([1])], "a.dem")))
      .rejects.toThrow("upload failed (403)");
  });
});
