// Gerçek masa.toml profilleri (pwsh -NoExit içinde `claude`), gerçek hook köprüsü ve gerçek daemon; yalnız `claude` komutu
// benzetimdir (gercekci_claude.py). Her sınama dosyası kendi geçici kökünü kurar.
import { spawn, spawnSync } from "node:child_process";
import type { ChildProcess } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, join, resolve } from "node:path";
import type { Page } from "@playwright/test";
import { DAEMON_RUN } from "./daemonRun";
import { freePort } from "./freePort";

const pyCandidates = [process.env.MASA_PYTHON ?? "", resolve("../.venv/Scripts/python.exe"), resolve("../../../../.venv/Scripts/python.exe")];
const PYTHON = pyCandidates.find((p) => p && existsSync(p)) ?? "python";

export const git = (cwd: string, ...args: string[]) =>
  spawnSync("git", ["-C", cwd, "-c", "user.name=Sınama", "-c", "user.email=sinama@ornek.invalid", ...args], { encoding: "utf8" }).stdout.trim();

export class GercekOrtam {
  root = "";
  private proc: ChildProcess | null = null;
  private info: { port: number; token: string } = { port: 0, token: "" };

  /** `hookless`: Claude Code hook'u kurulmamış bilgisayar; `claude` npm kurulumundaki gibi node üzerinden açılır. */
  constructor(private readonly hookless = false) {}

  get repo(): string { return join(this.root, "code", "alfa"); }
  get home(): string { return join(this.root, "ev"); }

  /** `accounts`: masa.local.toml'a eklenecek [[accounts]] blokları (`{ev}` = geçici ev klasörü). */
  async setup(accounts = ""): Promise<void> {
    this.root = mkdtempSync(join(tmpdir(), "purrdesk-profil-"));
    const { root, repo, home } = this;
    const card = join(root, "vault", "projeler", "Alfa");
    const bin = join(root, "bin");
    for (const d of [repo, card, bin, home, join(root, "vault", "00-ozet")]) mkdirSync(d, { recursive: true });
    writeFileSync(join(root, "vault", "AGENTS.md"), "# AGENTS.md\n");
    writeFileSync(join(root, "vault", "inbox.md"), "# Inbox\n");
    writeFileSync(join(card, "Alfa.md"), `---\ntype: proje\ndurum: aktif\nid: alfa\nklasör: ${repo}\nsensitivity: E0\n---\n# Alfa\n`);
    writeFileSync(join(home, ".gitconfig"), "[user]\n\tname = Sınama\n\temail = sinama@ornek.invalid\n");
    git(repo, "init", "-q", "-b", "main");
    git(repo, "commit", "-q", "--allow-empty", "-m", "ilk");
    copyFileSync(resolve("../masa.toml"), join(root, "masa.toml"));
    writeFileSync(join(root, "masa.local.toml"), '[paths]\nvault_root = "vault"\ncode_root = "code"\ndata_dir = "data"\n'
      + accounts.replaceAll("{ev}", home.replaceAll("\\", "/")));
    // npm kurulumundaki gibi iki dosya: kabuk .ps1'i, daemon .cmd'yi çalıştırır.
    const script = resolve("e2e/gercekci_claude.py");
    // Gerçeği gibi node altında: Purrdesk terminaldeki ajanı süreç ağacından tanır.
    const cli = join(bin, "node_modules", "@anthropic-ai", "claude-code", "cli.js");
    mkdirSync(join(cli, ".."), { recursive: true });
    writeFileSync(cli, `const r = require("node:child_process").spawnSync(${JSON.stringify(PYTHON)}, [${JSON.stringify(script)}, ...process.argv.slice(2)], { stdio: "inherit" });\nprocess.exit(r.status ?? 1);\n`);
    const run = `"${process.execPath}" "${cli}"`;
    writeFileSync(join(bin, "claude.cmd"), `@${run} %*\r\n`);
    writeFileSync(join(bin, "claude.ps1"), `& ${run} @args\nexit $LASTEXITCODE\n`);
    await this.start();
  }

  /** Daemon'ı aynı klasörde (yeniden) başlatır. */
  async start(): Promise<void> {
    const { root, home } = this;
    const port = await freePort();
    const json = join(root, "data", "runtime", "daemon.json");
    rmSync(json, { force: true });
    const proc = spawn(PYTHON, [...DAEMON_RUN, "--root", root, "--port", String(port)], {
      cwd: resolve("../daemon/src"), stdio: "ignore",
      env: { ...process.env, PATH: `${join(root, "bin")}${delimiter}${process.env.PATH ?? process.env.Path ?? ""}`, Path: undefined, USERPROFILE: home, HOME: home,
        CODEX_HOME: join(home, ".codex"), MASA_DAEMON_JSON: json, SINAMA_KOPRU: resolve("../tools/masa_hook.py"),
        SINAMA_HOOKSUZ: this.hookless ? "1" : "" },
    });
    this.proc = proc;
    const deadline = Date.now() + 30_000;
    while (!existsSync(json)) {
      if (proc.exitCode !== null) throw new Error(`daemon çıktı (kod ${proc.exitCode})`);
      if (Date.now() > deadline) throw new Error("daemon hazır olmadı");
      await new Promise((r) => setTimeout(r, 100));
    }
    this.info = JSON.parse(readFileSync(json, "utf8"));
  }

  kill(): void {
    if (this.proc?.pid) spawnSync("taskkill", ["/F", "/T", "/PID", String(this.proc.pid)]);
    this.proc = null;
  }

  dispose(): void {
    this.kill();
    try { rmSync(this.root, { recursive: true, force: true }); } catch { /* daemon dosyayı bırakınca silinir */ }
  }

  open(page: Page, hash: string) { return page.goto(`/?port=${this.info.port}&token=${this.info.token}${hash}`); }
}

export const screenText = (page: Page) => page.evaluate(() => {
  const id = document.querySelector<HTMLElement>(".xterm-box:not([hidden])")?.dataset.term;
  const reg = (window as unknown as { __masaTerms?: Map<string, { buffer: { active: { length: number; getLine(i: number): { translateToString(trim: boolean): string } | undefined } } }> }).__masaTerms;
  const b = id ? reg?.get(id)?.buffer.active : undefined;
  return b ? Array.from({ length: b.length }, (_, i) => b.getLine(i)?.translateToString(true) ?? "").join("\n").trim() : "";
});
export const chat = (page: Page) => page.locator(".chat-pane");
export const box = (page: Page) => chat(page).getByRole("combobox", { name: "İstem" });
export const ask = async (page: Page, text: string) => { await box(page).fill(text); await box(page).press("Enter"); };
export const focusTerm = (page: Page) => page.locator(".xterm-box:not([hidden]) .xterm-host").click({ position: { x: 40, y: 40 } });

/** Ayarı arayüzün kendi yolundan yazar (depo ve daemon). */
export const setSetting = (page: Page, key: string, value: boolean) => page.evaluate(async ([k, v]) => {
  const path = "/src/app/actions/sessionActions.ts";
  const actions = await import(/* @vite-ignore */ path);
  await actions.setSetting(k, v);
}, [key, value] as const);

export async function report(page: Page): Promise<void> {
  console.log("EKRAN:", (await page.locator("body").innerText().catch(() => "?")).slice(0, 3000));
  console.log("TERMİNAL:", (await screenText(page).catch(() => "?")).slice(-1500));
}
