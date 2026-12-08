import { tanstackRouter } from "@tanstack/router-plugin/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [tanstackRouter({ target: "react", autoCodeSplitting: true }), react()],
  server: {
    port: 5174,
    // Same scope as the admin host in production (deploy/app/nginx.admin.conf): the user API is not reachable from here.
    proxy: {
      "/api/admin": "http://localhost:8000",
    },
  },
});
