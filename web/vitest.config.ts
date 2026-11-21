import { fileURLToPath } from "node:url";

import { defineConfig } from "vitest/config";

// The app resolves `@/…` through tsconfig paths; vitest needs the same alias for component tests.
export default defineConfig({
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
  },
});
