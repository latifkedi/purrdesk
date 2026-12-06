// P30 (Ö12): önerili yazma akışı. Saf durum makinesi (vitest) + daemon çağrısı. Arayüz yol yollamaz.
import { TR } from "../metin/tr";
import type { VaultApplyResult, VaultEditParams, VaultProposal } from "./protocol.gen";

export type WriteState =
  | { phase: "loading" }
  | { phase: "ready"; proposal: VaultProposal; note?: string }
  | { phase: "writing"; proposal: VaultProposal }
  | { phase: "done"; message: string }
  | { phase: "conflict-gone"; message: string }
  | { phase: "error"; message: string; proposal?: VaultProposal };

export type WriteAction =
  | { type: "proposed"; proposal: VaultProposal }
  | { type: "apply" }
  | { type: "applied"; result: VaultApplyResult }
  | { type: "failed"; message: string }
  | { type: "reload" };

export function writeReducer(state: WriteState, action: WriteAction): WriteState {
  switch (action.type) {
    case "reload":
      return { phase: "loading" };
    case "proposed":
      return { phase: "ready", proposal: action.proposal };
    case "apply":
      // Yalnız hazır öneri onaylanır; çift tıklama ikinci yazma göndermez.
      return state.phase === "ready" ? { phase: "writing", proposal: state.proposal } : state;
    case "applied": {
      const r = action.result;
      if (r.status === "written") return { phase: "done", message: TR.yazma.yazildi };
      if (r.status === "unchanged") return { phase: "done", message: TR.yazma.degisiklikYok };
      if (r.proposal) return { phase: "ready", proposal: r.proposal, note: TR.yazma.cakisma };
      return { phase: "conflict-gone", message: r.message ? `${TR.yazma.cakismaHedefYok} (${r.message})` : TR.yazma.cakismaHedefYok };
    }
    case "failed":
      return { phase: "error", message: action.message, proposal: "proposal" in state ? state.proposal : undefined };
  }
}

/** Onaylanan istek: öneriyi üreten parametreler + önerinin dayandığı sha (daemon yeniden denetler). */
export function applyParams(edit: VaultEditParams, proposal: VaultProposal) {
  return { ...edit, base_sha256: proposal.sha256 };
}

export const DIFF_SIGN: Record<string, string> = { del: "−", add: "+", ctx: " ", hunk: "" };
