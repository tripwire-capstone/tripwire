import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Port 5174 so it doesn't clash with the prototype frontend on 5173.
// /api goes to the Tripwire backend (docker compose in signals/backend), except Laminar's own routes,
// which go to a self-hosted Laminar on this machine: on AWS both live on one address, and the setup
// and Members pages rely on that (src/api/laminar.js). Laminar's sign-in checks the Origin header, so
// it's rewritten to Laminar's own. Only used with TRIPWIRE_DEV_LOGIN in the backend's .env.
// The build uses relative asset paths ("./assets/..."); index.html's <base href> decides where they
// resolve, so the same build works at "/" or under a prefix like "/tripwire/" (src/basePath.js).
const LAMINAR = "http://localhost:5667";

export default defineConfig(({ command }) => ({
  plugins: [react()],
  base: command === "build" ? "./" : "/",
  server: {
    port: 5174,
    // The first matching path wins, so Laminar's routes come before /api.
    proxy: {
      ...Object.fromEntries(["/api/auth", "/api/workspaces", "/api/projects"].map((path) => [path, {
        target: LAMINAR,
        configure: (proxy) => proxy.on("proxyReq", (request) => request.setHeader("origin", LAMINAR)),
      }])),
      "/api": "http://localhost:8080",
    },
  },
}));
