import { defineConfig } from "vite";

export default defineConfig({
  esbuild: { jsx: "automatic", jsxImportSource: "preact" },
  build: {
    lib: { entry: "src/index.ts", name: "DoorDeskWidget", formats: ["iife"], fileName: () => "widget.js" },
    target: "es2019",
  },
});
