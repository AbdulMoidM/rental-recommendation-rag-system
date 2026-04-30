import { spawn } from "node:child_process";
import { cpSync, existsSync } from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(scriptDir, "..");
const nextDir = path.join(projectRoot, ".next");
const standaloneDir = path.join(nextDir, "standalone");
const standaloneServer = path.join(standaloneDir, "server.js");
const staticDir = path.join(nextDir, "static");
const standaloneStaticDir = path.join(standaloneDir, ".next", "static");
const publicDir = path.join(projectRoot, "public");
const standalonePublicDir = path.join(standaloneDir, "public");

if (!existsSync(standaloneServer)) {
  console.error("Missing .next/standalone/server.js. Run `npm run build` first.");
  process.exit(1);
}

if (existsSync(staticDir)) {
  cpSync(staticDir, standaloneStaticDir, { recursive: true, force: true });
}

if (existsSync(publicDir)) {
  cpSync(publicDir, standalonePublicDir, { recursive: true, force: true });
}

const child = spawn(process.execPath, [standaloneServer], {
  cwd: standaloneDir,
  stdio: "inherit",
  env: {
    ...process.env,
    HOSTNAME: process.env.HOSTNAME || "localhost",
    PORT: process.env.PORT || "3000"
  }
});

child.on("error", (error) => {
  console.error("Failed to start standalone server:", error);
  process.exit(1);
});

child.on("exit", (code, signal) => {
  if (signal) {
    process.kill(process.pid, signal);
    return;
  }

  process.exit(code ?? 0);
});
