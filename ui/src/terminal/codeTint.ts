// Kod bloklarında renksiz vurgu: yorumlar soluk, anahtar sözcükler kalın, metinler bir ton açık. Siyah-beyaz çizgi bozulmaz,
// paket gerekmez. Dil bilgisi yaklaşıktır; tanınmayan dilde ve çok uzun kodda metin olduğu gibi kalır.
export type TintKind = "" | "c" | "s" | "k";
export interface Tint { kind: TintKind; value: string }

const C_LIKE = "async|await|break|case|catch|class|const|continue|default|delete|do|else|enum|export|extends|false|finally|for|from|function|if|implements|import|in|instanceof|interface|let|new|null|of|private|protected|public|return|static|super|switch|this|throw|true|try|type|typeof|undefined|var|void|while|yield";
const PY = "and|as|assert|async|await|break|class|continue|def|del|elif|else|except|False|finally|for|from|global|if|import|in|is|lambda|None|nonlocal|not|or|pass|raise|return|self|True|try|while|with|yield|match|case";
const RUST = "as|async|await|break|const|continue|crate|dyn|else|enum|extern|false|fn|for|if|impl|in|let|loop|match|mod|move|mut|pub|ref|return|self|Self|static|struct|super|trait|true|type|unsafe|use|where|while";
const GO = "break|case|chan|const|continue|default|defer|else|fallthrough|false|for|func|go|goto|if|import|interface|map|nil|package|range|return|select|struct|switch|true|type|var";
const SQL = "select|from|where|and|or|not|null|insert|into|values|update|set|delete|create|table|index|drop|alter|join|left|right|inner|outer|on|group|by|order|limit|offset|as|distinct|having|union|case|when|then|else|end|primary|key|references|default|with";
const SH = "if|then|else|elif|fi|for|in|do|done|while|case|esac|function|return|export|local|set|echo|cd|sudo";
const PS = "if|else|elseif|foreach|for|while|function|param|return|try|catch|finally|throw|switch|in|begin|process|end";

interface Lang { words: RegExp; comment: string; caseless?: boolean; strings: string }
const QUOTES = `"(?:\\\\.|[^"\\\\\\n])*"|'(?:\\\\.|[^'\\\\\\n])*'`;
const make = (words: string, comment: string, caseless = false, strings = QUOTES): Lang => ({ words: new RegExp(`^(?:${words})$`, caseless ? "i" : ""), comment, caseless, strings });
const SLASH = "\\/\\/[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/";
const HASH = "(?<![\\w$&])#[^\\n]*";
const LANGS: Record<string, Lang> = {};
const add = (names: string, l: Lang) => { for (const n of names.split(" ")) LANGS[n] = l; };
add("ts tsx js jsx typescript javascript mjs cjs java kotlin kt cs csharp c cpp h hpp swift php dart scala", make(C_LIKE, SLASH, false, `${QUOTES}|\`(?:\\\\.|[^\`\\\\])*\``));
add("py python", make(PY, HASH, false, `"""[\\s\\S]*?"""|'''[\\s\\S]*?'''|${QUOTES}`));
add("rs rust", make(RUST, SLASH, false, `"(?:\\\\.|[^"\\\\])*"`));
add("go golang", make(GO, SLASH, false, `${QUOTES}|\`[^\`]*\``));
add("sql", make(SQL, "--[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/", true));
add("sh bash zsh shell console", make(SH, HASH));
add("ps1 powershell pwsh", make(PS, `<#[\\s\\S]*?#>|${HASH}`, true));
add("yaml yml toml ini dockerfile", make("true|false|null|yes|no|on|off", HASH, true));
add("json jsonc json5", make("true|false|null", SLASH));
add("css scss less", make("important|media|supports|keyframes|layer|import", "\\/\\*[\\s\\S]*?\\*\\/"));

const MAX = 60_000;

/** Kodu parçalara ayırır; parçaların birleşimi her zaman girdinin kendisidir. */
export function tintCode(lang: string, code: string): Tint[] {
  const l = LANGS[lang.trim().toLowerCase().split(/[\s:{]/)[0]];
  if (!l || code.length > MAX) return [{ kind: "", value: code }];
  const re = new RegExp(`(${l.comment})|(${l.strings})|([A-Za-z_][\\w]*)`, "g");
  const out: Tint[] = [];
  const push = (kind: TintKind, value: string) => {
    const last = out[out.length - 1];
    if (last && last.kind === kind) last.value += value; else out.push({ kind, value });
  };
  let at = 0;
  for (const m of code.matchAll(re)) {
    if (m.index > at) push("", code.slice(at, m.index));
    push(m[1] !== undefined ? "c" : m[2] !== undefined ? "s" : l.words.test(m[0]) && code[m.index - 1] !== "." && code[m.index - 1] !== "-" ? "k" : "", m[0]);
    at = m.index + m[0].length;
  }
  if (at < code.length) push("", code.slice(at));
  return out;
}
