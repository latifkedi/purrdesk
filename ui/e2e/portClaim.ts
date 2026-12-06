import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { freePort } from "./freePort";

// Paralel e2e: iki koşu aynı varsayılan portu (5173/8780) almasın diye port başına tmpdir'de kilit klasörü.
// Kilit sahibi süreç ölmüşse (yarıda kesilen koşu) bayat sayılır ve devralınır. Koşu çıkışında kilitler silinir.
const held: string[] = [];
let hooked = false;

function alive(pid: number): boolean {
  try { process.kill(pid, 0); return true; } catch (e) { return (e as NodeJS.ErrnoException).code === "EPERM"; }
}

function tryLock(dir: string): boolean {
  for (let i = 0; i < 2; i++) {
    try {
      mkdirSync(dir);
      writeFileSync(join(dir, "pid"), String(process.pid));
      return true;
    } catch {
      let pid = 0;
      try { pid = Number(readFileSync(join(dir, "pid"), "utf8")); } catch { /* pid yazılmadan kesilmiş: bayat */ }
      if (pid && alive(pid)) return false;
      rmSync(dir, { recursive: true, force: true }); // bayat kilit
    }
  }
  return false;
}

function isFree(port: number): Promise<boolean> {
  return new Promise((done) => {
    const srv = createServer();
    srv.once("error", () => done(false));
    srv.listen(port, "127.0.0.1", () => srv.close(() => done(true)));
  });
}

function release(): void {
  for (const d of held) rmSync(d, { recursive: true, force: true });
}

/** Tercih edilen port kilitlenip boşsa o; değilse işletim sisteminden boş port (kilitli). */
export async function claimPort(preferred: number): Promise<number> {
  if (!hooked) {
    hooked = true;
    process.once("exit", release);
    for (const sig of ["SIGINT", "SIGTERM"] as const) process.once(sig, () => { release(); process.exit(1); });
  }
  for (let i = 0; i < 20; i++) {
    const port = i === 0 ? preferred : await freePort();
    const dir = join(tmpdir(), `masa-e2e-port-${port}`);
    if (!tryLock(dir)) continue;
    held.push(dir);
    if (await isFree(port)) return port;
    rmSync(dir, { recursive: true, force: true });
    held.pop();
  }
  throw new Error("e2e için boş port bulunamadı");
}
