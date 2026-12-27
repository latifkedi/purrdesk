// P34: worktree satırı metinleri ve şablon süzgeci. Saf işlevler; HTML üretmez (metinler düz metin düğümü olarak basılır).
import { ago } from "./format";
import { t } from "./dil";
import { gitNedenText, worktreeEngelText } from "../metin/daemon";
import type { LaunchTemplate, WorktreeCheckResult, WorktreeCommitResult, WorktreeCreateResult, WorktreeInfo, WorktreeMergeResult, WorktreePruneResult, WorktreeRemoveResult, WorktreeViewItem } from "./protocol.gen";
import type { LaunchTarget } from "./store";

/** Satır başlığı: dal adı ya da ayrık HEAD (kısa commit ile). */
export function wtTitle(w: WorktreeInfo): string {
  if (w.branch) return w.branch;
  return w.commit ? t(`ayrık HEAD (${w.commit.hash})`, `detached HEAD (${w.commit.hash})`) : t("ayrık HEAD", "detached HEAD");
}

/** İkinci satır parçaları: değişen sayısı, son commit, zaman. */
export function wtMeta(w: WorktreeInfo, now: number): string[] {
  if (w.missing) return [t("klasör diskte yok", "folder missing on disk")];
  const parts: string[] = [];
  parts.push(w.changed == null ? t("durum okunamadı", "status unreadable") : w.changed === 0 ? t("temiz", "clean") : t(`${w.changed} değişen`, `${w.changed} changed`));
  if (w.commit) {
    const subject = w.commit.subject.length > 48 ? `${w.commit.subject.slice(0, 47)}…` : w.commit.subject;
    const rel = ago(w.commit.ts, now);
    parts.push(`${w.commit.hash} ${subject}`, rel === t("şimdi", "now") ? t("az önce", "just now") : t(`${rel} önce`, `${rel} ago`));
  }
  return parts;
}

export interface WtFlag { id: string; text: string; tone: "ok" | "warn" | "info" }

/** Rozetler: ana klasör, kilit, birleşme, içindeki terminal. */
export function wtFlags(w: WorktreeInfo): WtFlag[] {
  const out: WtFlag[] = [];
  if (w.is_main) out.push({ id: "main", text: t("ana klasör", "main folder"), tone: "info" });
  if (w.locked) out.push({ id: "locked", text: t("kilitli", "locked"), tone: "warn" });
  if (w.prunable) out.push({ id: "prunable", text: t("eksik", "missing"), tone: "warn" });
  if (!w.is_main && w.merged === true) out.push({ id: "merged", text: t("birleşmiş", "merged"), tone: "ok" });
  if (!w.is_main && w.merged === false) out.push({ id: "unmerged", text: t("birleşmemiş", "unmerged"), tone: "warn" });
  if (w.terminals.length > 0) out.push({ id: "term", text: `terminal ${w.terminals.length}`, tone: "info" });
  return out;
}

/** Sil düğmesinin ipucu. */
export function removeHint(w: WorktreeInfo): string {
  return w.removable ? t("Birleşmiş, temiz, kilitsiz: silinebilir", "Merged, clean, unlocked: can be deleted") : (w.blocked_reason ? worktreeEngelText(w.blocked_reason) : t("Silinemez", "Can't be deleted"));
}

/** Silme sonucu; dal silinemediyse git'in nedeni parantez içinde, klasör tümüyle silinemediyse yolu sonda kalır. */
export function removedText(r: WorktreeRemoveResult): string {
  const [, main = r.message, left] = /^(.*); klasörün tamamı silinemedi [^:]*: (.*)$/s.exec(r.message) ?? [];
  const rest = left ? t(`. Klasörün tamamı silinemedi (bir program kullanıyor); kalanını elle sil: ${left}`, `. Some of the folder could not be deleted (a program is using it); delete the rest yourself: ${left}`) : "";
  if (r.branch_deleted) return t("Worktree ve dal silindi", "Worktree and branch deleted") + rest;
  const why = /^Worktree silindi; dal silinemedi \((.*)\)$/s.exec(main)?.[1];
  return t(main, `Worktree deleted; the branch could not be deleted${why ? ` (${gitNedenText(why)})` : ""}`) + rest;
}

/** Anahtar: bu değişince liste yeniden okunur (git durumu, terminal listesi). */
export function refreshKey(gitSig: string, terminalSig: string): string {
  return `${gitSig}#${terminalSig}`;
}

/** Hedefe uyan şablonlar: proje hedefinde "project", şef hedefinde "chief". */
export function templatesFor(items: readonly LaunchTemplate[], target: LaunchTarget): LaunchTemplate[] {
  const want = target.kind === "project" ? "project" : "chief";
  return items.filter((t) => t.where === want);
}

/** Oluşturma reddinin açıklaması; git'in kendi satırı varsa sona eklenir. */
export function createRefusal(r: WorktreeCreateResult): string {
  const kept = t(" Yarım kalan dal ve klasör silinmedi; terminalden kontrol et.", " The unfinished branch and folder were not deleted; check them in a terminal.");
  const text = (() => {
    switch (r.reason) {
      case "bad_name": return t("Bu dal adı kullanılamaz. Boşluk, baştaki tire ve ~ ^ : ? * [ gibi işaretler olmaz.", "This branch name can't be used. Spaces, a leading dash and characters such as ~ ^ : ? * [ are not allowed.");
      case "exists": return t("Bu adda bir dal zaten var. Başka bir ad yaz.", "A branch with this name already exists. Type another name.");
      case "conflict": return t("Var olan bir dal bu adla çakışıyor (ör. \"a\" varken \"a/b\" açılamaz).", "An existing branch conflicts with this name (for example, \"a/b\" can't exist next to \"a\").");
      case "base_missing": return t("Taban dal bulunamadı. Listeden yeniden seç.", "The base branch was not found. Pick it again from the list.");
      case "no_commits": return t("Depoda henüz commit yok. Önce ilk commit'i yap.", "The repository has no commits yet. Make the first commit.");
      case "path_exists": return t("Hedef klasör zaten var. Başka bir dal adı yaz.", "The target folder already exists. Type another branch name.");
      case "path_blocked": return t("Hedef klasör kod klasörünün dışına çıkıyor ya da kullanılamıyor.", "The target folder is outside the code folder or can't be used.");
      case "limit": return t("Bu projede 100 worktree var. Önce bitenleri sil.", "This project has 100 worktrees. Remove finished ones first.");
      case "timeout": return t("Git 60 saniyede bitirmedi; değişiklik geri alındı.", "Git did not finish in 60 seconds; the change was undone.");
      case "timeout_partial": return t("Git 60 saniyede bitirmedi.", "Git did not finish in 60 seconds.") + kept;
      case "failed_partial": return t("Worktree oluşturulamadı.", "Could not create the worktree.") + kept;
      default: return t("Worktree oluşturulamadı.", "Could not create the worktree.");
    }
  })();
  return r.detail ? `${text} (git: ${r.detail})` : text;
}

/** Temizliğe aday: klasörü diskte olmayan, kilitsiz ve terminalsiz kayıt. Son kararı daemon verir. */
export function prunable(items: readonly WorktreeInfo[]): WorktreeInfo[] {
  return items.filter((w) => !w.is_main && w.missing && !w.locked && w.terminals.length === 0);
}

/** Onaylandığı hâlde korunan kaydın nedeni. */
export function keptText(reason: WorktreePruneResult["kept"][number]["reason"]): string {
  switch (reason) {
    case "locked": return t("kilitli", "locked");
    case "present": return t("klasörün silindiği kesin değil (çıkarılabilir ya da ağ sürücüsünde olabilir)", "the folder may still exist (it may be on a removable or network drive)");
    case "terminal": return t("içinde çalışan terminal var", "a terminal is running in it");
    case "submodule": return t("alt modül deposu içeriyor", "it contains a submodule repository");
    case "unreachable": return t("hiçbir dalda olmayan commit var; önce o commit'e dal ver", "it has a commit that is on no branch; create a branch for it first");
    case "staged": return t("hazırlanmış ama commit'lenmemiş değişiklik var", "it has staged changes that were never committed");
    default: return t("durumu okunamadı", "its state could not be read");
  }
}

/** Dosya durum harfinin (M A D T U ?) açıklaması. */
export function fileStatusText(status: string): string {
  switch (status) {
    case "M": return t("değişti", "modified");
    case "A": return t("eklendi", "added");
    case "D": return t("silindi", "deleted");
    case "T": return t("türü değişti", "type changed");
    case "U": return t("çakışma", "conflict");
    case "?": return t("izlenmiyor", "untracked");
    default: return status;
  }
}

/** Oluşturma sonrası bağlanan ve bağlanmayan bağımlılık klasörleri. */
export function linkNotes(links: { linked: string[]; skipped: string[]; copied?: string[]; notCopied?: string[] }): string[] {
  const out: string[] = [];
  if (links.linked.length > 0) out.push(t(`Bağlandı: ${links.linked.join(", ")}.`, `Linked: ${links.linked.join(", ")}.`));
  if (links.linked.some((x) => /(^|[\\/])node_modules$/.test(x))) {
    out.push(t("Burada npm ci çalıştırma: ana klasörün node_modules'ünü boşaltır.", "Don't run npm ci here: it empties the main folder's node_modules."));
  }
  if (links.skipped.length > 0) {
    out.push(t(`Bağlanmadı: ${links.skipped.join(", ")} (ana klasörün koduna bağlı ya da bağlantı kurulamadı).`,
      `Not linked: ${links.skipped.join(", ")} (tied to the main folder's code, or the link could not be made).`));
  }
  if (links.copied?.length) out.push(t(`Kopyalandı: ${links.copied.join(", ")}.`, `Copied: ${links.copied.join(", ")}.`));
  if (links.notCopied?.length) out.push(t(`Kopyalanamadı: ${links.notCopied.join(", ")}.`, `Not copied: ${links.notCopied.join(", ")}.`));
  return out;
}

export interface MergePreview { text: string; files: string[] }

/** Commit'lenmiş hâliyle ana dala birleşirse ne olur. Hesaplanamadıysa ya da birleşecek commit yoksa null. */
export function mergePreview(i: Pick<WorktreeViewItem, "info" | "ahead" | "conflicts">, base: string): MergePreview | null {
  const files = i.conflicts;
  if (i.info.is_main || !i.ahead || files == null) return null;
  if (files.length === 0) return { text: t(`${base} dalına çakışmadan birleşir.`, `Merges into ${base} without conflicts.`), files };
  return {
    text: t(`${base} dalına birleşirse ${files.length} dosya çakışır:`, files.length === 1 ? `Merging into ${base} would conflict in 1 file:` : `Merging into ${base} would conflict in ${files.length} files:`),
    files,
  };
}

/** Birleştirme düğmesi: birleşecek commit var ve çakışma görünmüyorsa çıkar. Commit'lenmemiş değişiklik varsa kapalı ve nedeni yazılır. */
export function mergeBlock(i: Pick<WorktreeViewItem, "info" | "ahead" | "conflicts">): { show: boolean; why: string } {
  if (i.info.is_main || !i.info.branch || !i.ahead || (i.conflicts?.length ?? 0) > 0) return { show: false, why: "" };
  if (i.info.changed !== 0) return { show: true, why: t("Önce bu worktree'deki değişiklikleri commit'le.", "Commit the changes in this worktree first.") };
  return { show: true, why: "" };
}

/** Ana dalı worktree'ye alma düğmesi: geride kalınan commit var ve çakışma görünmüyorsa çıkar. */
export function updateBlock(i: Pick<WorktreeViewItem, "info" | "behind" | "conflicts">): { show: boolean; why: string } {
  if (i.info.is_main || !i.info.branch || !i.behind || (i.conflicts?.length ?? 0) > 0) return { show: false, why: "" };
  if (i.info.changed !== 0) return { show: true, why: t("Önce bu worktree'deki değişiklikleri commit'le.", "Commit the changes in this worktree first.") };
  return { show: true, why: "" };
}

/** Ana dalı worktree'ye alma reddi: aynı kodlar, yazılan klasör bu kez worktree'dir. */
export function updateRefusal(r: WorktreeMergeResult, base: string): string {
  const text = (() => {
    switch (r.reason) {
      case "main_busy": return t("Bu worktree'de yarım kalmış bir git işlemi var (birleştirme, rebase vb.). Önce onu bitir.", "This worktree has an unfinished git operation (merge, rebase and so on). Finish it first.");
      case "main_dirty": return t("Bu worktree'de commit'lenmemiş değişiklik var. Önce commit'le.", "This worktree has uncommitted changes. Commit them first.");
      case "nothing": return t(`Bu dalda ${base} dalının bütün commit'leri zaten var.`, `This branch already has every commit from ${base}.`);
      case "failed_partial": case "timeout_partial": return t("Tamamlanamadı. Bu worktree yarım kalmış olabilir; terminalde git status ile bak.", "Could not finish. This worktree may be left half-way; check it with git status in a terminal.");
      default: return null;
    }
  })();
  if (text === null) return mergeRefusal(r, base);
  return r.detail ? `${text} (git: ${r.detail})` : text;
}

const PROMPT_FILES = 40;
/** İstemdeki dosya listesi; uzun listenin kalanını ajan git'ten görür. */
const promptFiles = (files: readonly string[]) => files.length <= PROMPT_FILES ? files.join(", ")
  : t(`${files.slice(0, PROMPT_FILES).join(", ")} ve ${files.length - PROMPT_FILES} dosya daha`, `${files.slice(0, PROMPT_FILES).join(", ")} and ${files.length - PROMPT_FILES} more`);

/** Klasörde yarım kalmış birleştirmenin (ya da rebase'in) çakışmalarını çözdüren istem. */
export function unmergedPrompt(files: readonly string[]): string {
  const list = promptFiles(files);
  return t(`Bu klasörde yarım kalmış bir git işlemi var (git status'a bak: birleştirme, rebase vb.). Şu dosyalardaki çakışmaları iki tarafın amacını koruyarak çöz: ${list}. Testleri çalıştır, sonra işlemi tamamla. İşlemi iptal etme ya da baştan başlatma.`,
    `This folder has an unfinished git operation (check git status: merge, rebase and so on). Resolve the conflicts in these files, keeping the intent of both sides: ${list}. Run the tests, then complete the operation. Do not abort or restart it.`);
}

/** Commit'i reddeden kancanın (lint, test vb.) nedenini ajana düzelttiren istem. */
export function commitFixPrompt(detail: string): string {
  return t(`Bu klasördeki değişiklikleri commit'lerken git reddetti (büyük olasılıkla deponun commit kancası). Git'in son satırı: "${detail}". Kancanın ne istediğini bul, nedenini düzelt ve kancanın çalıştırdığı denetimi yeniden çalıştırıp geçtiğini gör. Kancayı atlama, commit'i ben yapacağım.`,
    `Git refused to commit the changes in this folder (most likely the repository's commit hook). Git's last line: "${detail}". Find out what the hook wants, fix the cause and run the hook's check again until it passes. Do not bypass the hook; I will make the commit.`);
}

/** Proje başına birleştirme öncesi kontrol komutu (ayar: proje kimliği -> komut). */
export const WORKTREE_CHECKS_KEY = "worktree_checks";
export function readChecks(settings: Record<string, unknown>): Record<string, string> {
  const raw = settings[WORKTREE_CHECKS_KEY];
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
  return Object.fromEntries(Object.entries(raw).filter((e): e is [string, string] => typeof e[1] === "string" && e[1].trim() !== ""));
}

/** Kontrol sonucunun tek satırı. */
export function checkText(r: WorktreeCheckResult): string {
  const s = Math.round((r.duration_ms ?? 0) / 1000);
  const took = s >= 60 ? t(`${Math.floor(s / 60)} dk ${s % 60} sn`, `${Math.floor(s / 60)} min ${s % 60} s`) : t(`${s} sn`, `${s} s`);
  if (r.stopped) return t("Kontrol durduruldu.", "The check was stopped.");
  if (r.timed_out) return t(`Kontrol ${took} sonra bitmediği için kapatıldı.`, `The check was closed because it had not finished after ${took}.`);
  if (r.ok) return t(`Kontrol geçti (${took}).`, `The check passed (${took}).`);
  return r.exit_code == null ? t("Kontrol başlatılamadı.", "The check could not be started.")
    : t(`Kontrol başarısız (çıkış kodu ${r.exit_code}, ${took}).`, `The check failed (exit code ${r.exit_code}, ${took}).`);
}

const CHECK_TAIL = 1500;
/** Düşen kontrolü ajana düzelttiren istem; çıktının sonu eklenir. */
export function checkFixPrompt(command: string, output: string): string {
  const tail = output.trim().slice(-CHECK_TAIL);
  return t(`Bu klasörde \`${command}\` komutu başarısız oldu. Nedenini bul, düzelt ve komutu yeniden çalıştırıp geçtiğini gör. Testi kapatma ya da atlama; commit'i ben yapacağım.${tail ? ` Çıktının sonu:\n${tail}` : ""}`,
    `The command \`${command}\` failed in this folder. Find the cause, fix it and run the command again until it passes. Do not disable or skip tests; I will make the commit.${tail ? ` End of the output:\n${tail}` : ""}`);
}

/** Birleştirme reddinin açıklaması; git'in kendi satırı varsa sona eklenir. */
export function mergeRefusal(r: WorktreeMergeResult, base: string): string {
  const kept = t(` Ana klasör yarım kalmış olabilir; terminalde git status ile bak.`, " The main folder may be left half-way; check it with git status in a terminal.");
  const text = (() => {
    switch (r.reason) {
      case "changed": return t("Ana klasör artık başka bir dalda. Yenile ve yeniden bak.", "The main folder is on another branch now. Refresh and check again.");
      case "main_busy": return t("Ana klasörde yarım kalmış bir git işlemi var (birleştirme, rebase vb.). Önce onu bitir.", "The main folder has an unfinished git operation (merge, rebase and so on). Finish it first.");
      case "main_dirty": return t("Ana klasörde commit'lenmemiş değişiklik var. Önce onları commit'le ya da geri al.", "The main folder has uncommitted changes. Commit or discard them first.");
      case "dirty": return t("Bu worktree'de commit'lenmemiş değişiklik var. Önce commit'le.", "This worktree has uncommitted changes. Commit them first.");
      case "nothing": return t(`Bu dalda ${base} dalına gelmeyen commit yok.`, `This branch has no commits missing from ${base}.`);
      case "detached": return t("Bu worktree bir dalda değil (ayrık HEAD).", "This worktree is not on a branch (detached HEAD).");
      case "conflict": return t(`Çakışma çıktı, hiçbir şey değişmedi: ${(r.files ?? []).join(", ")}`, `There are conflicts, nothing was changed: ${(r.files ?? []).join(", ")}`);
      case "overwrite": return t(`Git'in izlemediği dosyaların üstüne yazacaktı, birleştirilmedi: ${(r.files ?? []).join(", ")}. Önce taşı ya da yeniden adlandır.`, `Not merged: it would overwrite files Git does not track: ${(r.files ?? []).join(", ")}. Move or rename them first.`);
      case "timeout": return t("Git 60 saniyede bitirmedi; birleştirme geri alındı.", "Git did not finish in 60 seconds; the merge was undone.");
      case "timeout_partial": return t("Git 60 saniyede bitirmedi.", "Git did not finish in 60 seconds.") + kept;
      case "failed_partial": return t("Birleştirilemedi.", "Could not merge.") + kept;
      default: return t("Birleştirilemedi, hiçbir şey değişmedi.", "Could not merge, nothing was changed.");
    }
  })();
  return r.detail ? `${text} (git: ${r.detail})` : text;
}

/** Adından sır taşıdığı anlaşılan dosyalar (yalnız uyarı; karar kullanıcının). `.env.example` gibi örnekler sayılmaz. */
export function secretLooking(paths: readonly string[]): string[] {
  return paths.filter((p) => {
    const name = (p.split("/").pop() ?? "").toLowerCase();
    if (/\.(example|sample|template|dist)$/.test(name)) return false;
    return /^\.env($|\.)|\.(pem|key|pfx|p12|kdbx)$|^id_(rsa|ed25519|ecdsa)$|^(credentials|secrets?)(\.|$)/.test(name);
  });
}

/** Commit reddinin açıklaması; git'in ya da kancanın son satırı varsa sona eklenir. */
export function commitRefusal(r: WorktreeCommitResult): string {
  const text = (() => {
    switch (r.reason) {
      case "changed": return t("Dosyalar bu arada değişti, commit yapılmadı. Yenilenen listeye bak ve yeniden dene.", "The files changed in the meantime, nothing was committed. Check the refreshed list and try again.");
      case "nothing": return t("Commit'lenecek değişiklik kalmamış.", "There is nothing left to commit.");
      case "too_many": return t("Bu kadar çok dosya buradan commit'lenemez. Terminalde git add ve git commit kullan.", "There are too many files to commit from here. Use git add and git commit in a terminal.");
      case "unmerged": return t("Çözülmemiş çakışma var. Önce onu çöz.", "There are unresolved conflicts. Resolve them first.");
      case "busy": return t("Bu klasörde yarım kalmış bir git işlemi var (birleştirme, rebase vb.). Onu terminalde bitir.", "This folder has an unfinished git operation (merge, rebase and so on). Finish it in a terminal.");
      case "locked": return t("Bu klasörde şu an başka bir git işlemi çalışıyor (belki ajan). Birazdan yeniden dene.", "Another git operation is running in this folder right now (maybe the agent). Try again in a moment.");
      case "detached": return t("Bu worktree bir dalda değil (ayrık HEAD).", "This worktree is not on a branch (detached HEAD).");
      case "identity": return t("Git'te ad ve e-posta ayarlı değil. Terminalde git config --global user.name ve user.email ile ayarla.", "Git has no name and e-mail set. Set them in a terminal with git config --global user.name and user.email.");
      case "timeout": return t("Git 60 saniyede bitirmedi. Dosyalar yerinde; terminalde git status ile bak.", "Git did not finish in 60 seconds. Your files are untouched; check with git status in a terminal.");
      default: return t("Commit yapılamadı. Dosyalar yerinde.", "Could not commit. Your files are untouched.");
    }
  })();
  return r.detail ? `${text} (git: ${r.detail})` : text;
}

/** Çakışmayı worktree'deki ajana verdirecek istem. */
export function conflictPrompt(base: string, files: readonly string[]): string {
  const list = promptFiles(files);
  return t(`${base} dalını bu dala birleştir (git merge ${base}). Şu dosyalardaki çakışmaları iki tarafın amacını koruyarak çöz: ${list}. Testleri çalıştır, sonra birleştirmeyi commit'le.`,
    `Merge ${base} into this branch (git merge ${base}). Resolve the conflicts in these files, keeping the intent of both sides: ${list}. Run the tests, then commit the merge.`);
}
