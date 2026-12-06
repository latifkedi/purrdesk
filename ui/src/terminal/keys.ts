// Terminal odaktayken klavye kararı (plan §4.5, §6.4): uygulama kısayolları xterm'e gitmeden yakalanır;
// Ctrl+C seçim varsa kopyalar, yoksa terminale gider; Ctrl+V ve Ctrl+Shift+V tarayıcının yapıştırmasına bırakılır
// (xterm yapıştırmayı köşeli yapıştırma kipine göre yollar).
import { eventCombo, resolveShortcut } from "../lib/shortcuts";
import { useStore } from "../lib/store";

export type KeyAction = "app" | "copy" | "paste" | "find" | "term";

type KeyLike = Pick<KeyboardEvent, "ctrlKey" | "shiftKey" | "altKey" | "metaKey" | "key">;

export function terminalKey(e: KeyLike, hasSelection: boolean): KeyAction {
  const combo = eventCombo(e);
  if (!combo) return "term";
  if ((combo === "Ctrl+C" || combo === "Ctrl+Shift+C") && hasSelection) return "copy";
  if (combo === "Ctrl+V" || combo === "Ctrl+Shift+V") return "paste";
  if (combo === "Ctrl+F") return "find"; // P32: terminalde geriye doğru arama (kabuğun ileri-karakter tuşu yerine)
  if (combo === "Ctrl+W") return "app"; // v0.3: Ctrl+W de güvenli kapatma yolundan (onay diyaloğu) geçer
  const hit = resolveShortcut(combo);
  // Ctrl+B yan sütun düğmesidir; proje görünümü dışında tmux/vim/ajan tuşu olarak terminale gider.
  if (hit && !(hit.id === "aside" && useStore.getState().view !== "project")) return "app";
  return "term";
}
