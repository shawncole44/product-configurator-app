import { createHash } from "node:crypto";
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join, relative } from "node:path";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import { viteSingleFile } from "vite-plugin-singlefile";

/** Writes dist/sw.js with the list of every built file, versioned by a hash of their contents. */
function serviceWorker(): Plugin {
  let outDir = "dist";
  return {
    name: "precache-service-worker",
    apply: "build",
    configResolved(c) {
      outDir = c.build.outDir;
    },
    closeBundle() {
      const files: string[] = [];
      const walk = (d: string) => {
        for (const f of readdirSync(d)) {
          const p = join(d, f);
          if (statSync(p).isDirectory()) walk(p);
          else if (f !== "sw.js") files.push(p);
        }
      };
      walk(outDir);
      const hash = createHash("sha256");
      for (const f of files.sort()) hash.update(f).update(readFileSync(f));
      const version = hash.digest("hex").slice(0, 12);
      const list = ["./", ...files.map((f) => "./" + relative(outDir, f).split("\\").join("/"))];
      const tpl = readFileSync("tools/sw-template.js", "utf8");
      writeFileSync(join(outDir, "sw.js"), tpl.replace("__VERSION__", version).replace("__PRECACHE__", JSON.stringify(list, null, 1)));
      writeFileSync(join(outDir, "version.json"), JSON.stringify({ version, builtAt: new Date().toISOString() }));
    },
  };
}

// `vite build --mode single` produces one self-contained HTML file (used for shareable previews).
export default defineConfig(({ mode }) => ({
  base: "./",
  plugins: mode === "single" ? [react(), viteSingleFile()] : [react(), serviceWorker()],
  build: mode === "single" ? { outDir: "dist-single", copyPublicDir: false } : {},
}));
