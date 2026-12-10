import { defineConfig } from "tsup";

export default defineConfig({
  entry: ["src/index.ts"],
  format: ["esm", "cjs"],
  dts: true,
  clean: true,
  target: "node18",
  // Laminar's SDK stays a real dependency, never bundled in
  external: ["@lmnr-ai/lmnr"],
});
