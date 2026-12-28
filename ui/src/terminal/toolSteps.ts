// Sohbet görünümünde araç adımları: adımın türü, okunur özeti, dosya değişikliğinin farkı ve çıktının hâli. Saf işlevler.
import { t } from "../lib/dil";

export type StepKind = "ask" | "read" | "edit" | "cmd" | "search" | "web" | "agent" | "plan" | "other";

const KINDS: Record<string, StepKind> = {
  read: "read", notebookread: "read", view: "read", view_image: "read",
  edit: "edit", multiedit: "edit", write: "edit", notebookedit: "edit", apply_patch: "edit",
  bash: "cmd", powershell: "cmd", shell: "cmd", shell_command: "cmd", exec_command: "cmd", local_shell: "cmd", bashoutput: "cmd", write_stdin: "cmd",
  grep: "search", glob: "search", ls: "search", toolsearch: "search",
  webfetch: "web", websearch: "web", web_search: "web",
  askuserquestion: "ask", request_user_input: "ask", exitplanmode: "plan", enterplanmode: "plan",
  task: "agent", agent: "agent", todowrite: "plan", update_plan: "plan",
};
export const stepKind = (name: string): StepKind => KINDS[name.toLowerCase()] ?? "other";

/** "mcp__sunucu__arac" yerine "sunucu · arac"; ötekiler olduğu gibi. */
export function stepName(name: string): string {
  const m = /^mcp__(.+?)__(.+)$/.exec(name);
  return m ? `${m[1]} · ${m[2]}` : name;
}

/** Codex kabuk çağrısında komut ["bash","-lc","…"] dizisidir; okunur hâli yalnız komuttur. */
export function commandText(v: unknown): string | null {
  if (typeof v === "string") return v;
  if (!Array.isArray(v) || !v.every((x) => typeof x === "string")) return null;
  const a = v as string[];
  return a.length === 3 && /^-(?:l?c|command)$/i.test(a[1]) ? a[2] : a.join(" ");
}

export interface FileEdit { path: string; mode: "edit" | "new" | "delete"; parts: { old: string; new: string }[] }

/** apply_patch gövdesi: dosya başına bölümler ("@@" ile ayrılan parçalar). */
export function patchEdits(text: string): FileEdit[] {
  const out: FileEdit[] = [];
  let cur: FileEdit | null = null;
  let part: { old: string[]; new: string[] } | null = null;
  const close = () => {
    if (cur && part && (part.old.length || part.new.length)) cur.parts.push({ old: part.old.join("\n"), new: part.new.join("\n") });
    part = null;
  };
  for (const line of text.replace(/\r\n?/g, "\n").split("\n")) {
    const h = /^\*\*\* (Update|Add|Delete) File: (.+)$/.exec(line);
    if (h) {
      close();
      cur = { path: h[2].trim(), mode: h[1] === "Add" ? "new" : h[1] === "Delete" ? "delete" : "edit", parts: [] };
      out.push(cur);
      continue;
    }
    if (!cur || line.startsWith("*** ")) continue;
    if (line.startsWith("@@")) { close(); continue; }
    part ??= { old: [], new: [] };
    if (line.startsWith("+")) part.new.push(line.slice(1));
    else if (line.startsWith("-")) part.old.push(line.slice(1));
    else { part.old.push(line.slice(1)); part.new.push(line.slice(1)); }
  }
  close();
  return out;
}

const str = (v: unknown): string | null => (typeof v === "string" ? v : null);

/** Dosya değiştiren adımın girdisinden değişiklikler; değilse ya da girdi okunamıyorsa undefined. */
export function editsOf(name: string, inputJson: string | null | undefined): FileEdit[] | undefined {
  if (!inputJson) return undefined;
  const key = name.toLowerCase();
  let v: unknown = inputJson;
  try { v = JSON.parse(inputJson); } catch { /* Codex yamayı düz metin verir */ }
  const o = (typeof v === "object" && v !== null ? v : {}) as Record<string, unknown>;
  const patch = typeof v === "string" ? v : str(o.input) ?? str(o.patch) ?? commandText(o.command) ?? "";
  if ((key === "apply_patch" || stepKind(name) === "cmd") && patch.includes("*** Begin Patch")) {
    const e = patchEdits(patch);
    return e.length ? e : undefined;
  }
  const path = str(o.file_path) ?? str(o.notebook_path);
  if (!path) return undefined;
  if (key === "edit" && str(o.old_string) !== null && str(o.new_string) !== null) return [{ path, mode: "edit", parts: [{ old: o.old_string as string, new: o.new_string as string }] }];
  if (key === "multiedit" && Array.isArray(o.edits)) {
    const parts = (o.edits as Record<string, unknown>[]).flatMap((e) => (str(e?.old_string) !== null && str(e?.new_string) !== null ? [{ old: e.old_string as string, new: e.new_string as string }] : []));
    return parts.length ? [{ path, mode: "edit", parts }] : undefined;
  }
  if (key === "write" && str(o.content) !== null) return [{ path, mode: "new", parts: [{ old: "", new: o.content as string }] }];
  if (key === "notebookedit" && str(o.new_source) !== null) return [{ path, mode: "edit", parts: [{ old: "", new: o.new_source as string }] }];
  return undefined;
}

export interface EditRow { kind: "ctx" | "add" | "del" | "gap"; text: string }
const MAX_CELLS = 400_000; // karşılaştırma tablosunun sınırı; daha büyük değişiklikte ortası olduğu gibi sil + ekle yazılır
const CONTEXT = 3;

const linesOf = (s: string) => {
  const a = s.replace(/\r\n?/g, "\n").split("\n");
  if (a[a.length - 1] === "") a.pop();
  return a;
};

/** İki metnin satır farkı. Uzun değişmeyen bölümler tek "gap" satırına iner. */
export function lineDiff(before: string, after: string): EditRow[] {
  const a = linesOf(before), b = linesOf(after);
  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head++;
  let tail = 0;
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;
  const x = a.slice(head, a.length - tail), y = b.slice(head, b.length - tail);
  const rows: EditRow[] = a.slice(0, head).map((text) => ({ kind: "ctx", text }));
  if (x.length * y.length > MAX_CELLS || !x.length || !y.length) {
    for (const text of x) rows.push({ kind: "del", text });
    for (const text of y) rows.push({ kind: "add", text });
  } else {
    const w = y.length + 1;
    const lcs = new Uint32Array((x.length + 1) * w);
    for (let i = x.length - 1; i >= 0; i--)
      for (let j = y.length - 1; j >= 0; j--)
        lcs[i * w + j] = x[i] === y[j] ? lcs[(i + 1) * w + j + 1] + 1 : Math.max(lcs[(i + 1) * w + j], lcs[i * w + j + 1]);
    let i = 0, j = 0;
    while (i < x.length || j < y.length) {
      if (i < x.length && j < y.length && x[i] === y[j]) { rows.push({ kind: "ctx", text: x[i] }); i++; j++; }
      else if (i < x.length && (j >= y.length || lcs[(i + 1) * w + j] >= lcs[i * w + j + 1])) rows.push({ kind: "del", text: x[i++] });
      else rows.push({ kind: "add", text: y[j++] });
    }
  }
  for (const text of a.slice(a.length - tail)) rows.push({ kind: "ctx", text });
  return foldContext(rows);
}

function foldContext(rows: EditRow[]): EditRow[] {
  const near = new Uint8Array(rows.length);
  rows.forEach((r, i) => {
    if (r.kind === "ctx") return;
    for (let k = Math.max(0, i - CONTEXT); k <= Math.min(rows.length - 1, i + CONTEXT); k++) near[k] = 1;
  });
  if (!near.includes(1)) return rows.slice(0, CONTEXT * 2);
  const out: EditRow[] = [];
  rows.forEach((r, i) => {
    if (near[i]) out.push(r);
    else if (out.length && out[out.length - 1].kind !== "gap" && near.indexOf(1, i) >= 0) out.push({ kind: "gap", text: "" });
  });
  return out;
}

export interface EditView { path: string; mode: FileEdit["mode"]; rows: EditRow[]; add: number; del: number }
export function editView(e: FileEdit): EditView {
  const rows: EditRow[] = [];
  for (const p of e.parts) {
    if (rows.length) rows.push({ kind: "gap", text: "" });
    rows.push(...lineDiff(p.old, p.new));
  }
  return { path: e.path, mode: e.mode, rows, add: rows.filter((r) => r.kind === "add").length, del: rows.filter((r) => r.kind === "del").length };
}

/** Codex kabuk çıktısı {"output": "...", "metadata": {"exit_code": 0}} biçiminde gelebilir; okunur kısmı alınır. */
export function outputText(raw: string): string {
  if (raw.startsWith("{") && raw.includes('"output"')) {
    try {
      const v = JSON.parse(raw) as { output?: unknown; metadata?: { exit_code?: unknown } };
      if (typeof v.output === "string") {
        const code = v.metadata?.exit_code;
        return typeof code === "number" && code !== 0 ? `Exit code ${code}\n${v.output}` : v.output;
      }
    } catch { /* düz metin */ }
  }
  // Codex'in düz metin başlığı: çıkış kodu, süre, parça numarası; asıl çıktı "Output:" satırından sonradır.
  const head = /^(?:Chunk ID: .*\n)?(?:Exit code: (-?\d+)\n)?Wall time: .*\n(?:Process exited with code (-?\d+)\n)?(?:Process running with session ID .*\n)?(?:(?:Original token count|Total output lines): .*\n)*Output:\n?/.exec(raw);
  if (head) {
    const code = Number(head[1] ?? head[2] ?? 0);
    const body = raw.slice(head[0].length);
    return code !== 0 ? `Exit code ${code}\n${body}` : body;
  }
  return raw.replace(/^<tool_use_error>([\s\S]*?)<\/tool_use_error>\s*$/, "Error: $1");
}

/** Çıktı ne söylüyor? denied: kullanıcı izin vermedi · error: araç hata verdi. Yalnız ajanların kendi kalıplarına bakar. */
export function outputState(output: string | undefined): "ok" | "error" | "denied" | "none" {
  if (output === undefined) return "none";
  if (/^The user doesn't want to (?:proceed|take this action)/.test(output) || /^(?:(?:exec_command|shell|shell_command) failed.*|exec command |patch |command )?rejected by user/i.test(output)) return "denied";
  return /^(?:Error:|Exit code:? -?[1-9]|Command failed|InputValidationError)/.test(output) ? "error" : "ok";
}

/** Grubun tek satırlık anlatımı: "3 dosya okundu, 2 komut, 1 dosya değişti". */
export function groupText(calls: readonly { name: string; edits?: readonly FileEdit[] }[]): string {
  const n: Partial<Record<StepKind, number>> = {};
  const files = new Set<string>();
  for (const c of calls) {
    const k = c.edits ? "edit" : stepKind(c.name);
    n[k] = (n[k] ?? 0) + 1;
    for (const e of c.edits ?? []) files.add(e.path);
  }
  const edits = files.size || n.edit || 0;
  const s = (v: number, one: string, many: string) => `${v} ${v === 1 ? one : many}`;
  const parts: string[] = [];
  if (edits) parts.push(t(`${edits} dosya değişti`, s(edits, "file changed", "files changed")));
  if (n.cmd) parts.push(t(`${n.cmd} komut`, s(n.cmd, "command", "commands")));
  if (n.read) parts.push(t(`${n.read} dosya okundu`, s(n.read, "file read", "files read")));
  if (n.search) parts.push(t(`${n.search} arama`, s(n.search, "search", "searches")));
  if (n.web) parts.push(t(`${n.web} web isteği`, s(n.web, "web request", "web requests")));
  if (n.agent) parts.push(t(`${n.agent} alt ajan`, s(n.agent, "subagent", "subagents")));
  if (n.ask) parts.push(t("sana soru", "a question for you"));
  if (n.plan) parts.push(t("plan", "plan"));
  if (n.other) parts.push(t(`${n.other} araç`, s(n.other, "tool", "tools")));
  return parts.join(", ");
}
