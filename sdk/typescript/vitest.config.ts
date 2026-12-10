import { transform } from "esbuild";
import { defineConfig } from "vitest/config";

// Vite's own transform can't lower standard decorators yet: esbuild can
export default defineConfig({
  plugins: [
    {
      name: "esbuild-decorators",
      enforce: "pre",
      async transform(code, id) {
        if (!id.endsWith(".ts") || id.includes("node_modules")) return;
        const out = await transform(code, {
          loader: "ts",
          target: "es2022",
          sourcemap: true,
          sourcefile: id,
        });
        return { code: out.code, map: out.map };
      },
    },
  ],
});
