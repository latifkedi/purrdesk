//! P48 dahili tarayıcı (şartname §2, §3.2, G2-G7): "main" penceresine çocuk WebView2 sekmeleri.
//! Çocuk webview'a IPC yetkisi verilmez; komutlar yalnız "main" görünümünden kabul edilir.
//! Kilit kuralı: `Browser::tabs` kilidi tutulurken hiçbir webview/pencere yöntemi çağrılmaz
//! (ana iş parçacığını bekleyen çağrılar COM olay işleyicileriyle kilitlenmesin).
use std::collections::{HashMap, VecDeque};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::webview::{Color, DownloadEvent, NewWindowResponse};
use tauri::{AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, Rect, State, Webview, WebviewBuilder, WebviewUrl};

use crate::daemon::env;
use crate::url::{is_allowed_navigation, parse_http_url, parse_local_url, parse_page_url};
use crate::window_state::main_window;

pub(crate) const MAX_TABS: usize = 10;
pub(crate) const KEEP_ALIVE: usize = 4;
pub(crate) const TEXT_MAX: usize = 12_288;
const MIN_SIDE: f64 = 10.0;
const UNAUTHORIZED: &str = "yetkisiz görünüm";

const EV_STATE: &str = "masa://browser-state";
const EV_DETAIL: &str = "masa://browser-detail";
const EV_NEW_TAB: &str = "masa://browser-new-tab";
const EV_BLOCKED: &str = "masa://browser-blocked";
const EV_CRASHED: &str = "masa://browser-crashed";
const EV_SHORTCUT: &str = "masa://browser-shortcut";
const EV_RELAYOUT: &str = "masa://browser-relayout";
/// Kapanışta arayüze: açık sekmelerin kalış sürelerini 500 ms içinde daemon'a göndersin (ipc.ts: BROWSER_EVENT_SHUTDOWN).
const EV_SHUTDOWN: &str = "masa://browser-shutdown";
const SHUTDOWN_FLUSH: Duration = Duration::from_millis(500);
/// saha(e): ilk sekmede `browser-profile` diske ilk kez kurulur (HDD/antivirüs altında 5 sn'yi aşabilir).
/// Başarılı ilk kurulumdan sonra olağan süreye iner; zaman aşımından sonra yeniden deneme yine 15 sn bekler.
const HOOK_TIMEOUT_FIRST: Duration = Duration::from_secs(15);
const HOOK_TIMEOUT: Duration = Duration::from_secs(5);

/// G2: her komutun ilk denetimi. Çocuk sekmeler (`browser-tab-*`) ve başka görünümler reddedilir.
pub(crate) fn ensure_main_webview(label: &str) -> Result<(), String> {
    if label == "main" {
        Ok(())
    } else {
        Err(UNAUTHORIZED.into())
    }
}

static SEQ: AtomicU64 = AtomicU64::new(0);

/// Monotonik, asla yeniden kullanılmayan etiket (HRESULT 0x8007139F önlemi).
fn next_label() -> String {
    format!("browser-tab-{}", SEQ.fetch_add(1, Ordering::SeqCst) + 1)
}

fn check_page_id(id: &str) -> Result<(), String> {
    let ok = (1..=64).contains(&id.len()) && id.bytes().all(|b| b.is_ascii_alphanumeric() || b"-_:".contains(&b));
    if ok {
        Ok(())
    } else {
        Err("geçersiz sayfa kimliği".into())
    }
}

/// Mantıksal piksel dikdörtgeni (arayüzün istediği ham değer saklanır, uygulanırken kıstırılır).
#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) struct LRect {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

/// Dikdörtgeni pencere iç alanına kıstırır; sonlu değilse ya da kenarı 10 px'ten küçük kalırsa None (gizle).
pub(crate) fn clamp_rect(r: LRect, win_w: f64, win_h: f64) -> Option<LRect> {
    if ![r.x, r.y, r.w, r.h, win_w, win_h].iter().all(|v| v.is_finite()) {
        return None;
    }
    let x = r.x.clamp(0.0, win_w.max(0.0));
    let y = r.y.clamp(0.0, win_h.max(0.0));
    let w = (r.x + r.w).min(win_w) - x;
    let h = (r.y + r.h).min(win_h) - y;
    (w >= MIN_SIDE && h >= MIN_SIDE).then_some(LRect { x, y, w, h })
}

/// AcceleratorKeyPressed: yalnız Masa kısayolları (ipc.ts BrowserShortcutKey); Ctrl+R, F5 olarak iletilir.
pub(crate) fn shortcut_key(vk: u32, ctrl: bool, shift: bool, alt: bool) -> Option<&'static str> {
    Some(match (vk, ctrl, shift, alt) {
        (0x4B, true, false, false) => "Ctrl+K",
        (0x4C, true, false, false) => "Ctrl+L",
        (0x54, true, false, false) => "Ctrl+T",
        (0x54, true, true, false) => "Ctrl+Shift+T",
        (0x57, true, false, false) => "Ctrl+W",
        (0x52, true, false, false) | (0x74, false, false, false) => "F5",
        (0x25, false, false, true) => "Alt+Left",
        (0x27, false, false, true) => "Alt+Right",
        (0x09, true, false, false) => "Ctrl+Tab",
        (0x09, true, true, false) => "Ctrl+Shift+Tab",
        (0x48, true, false, false) => "Ctrl+H",
        (0x44, true, false, false) => "Ctrl+D",
        _ => return None,
    })
}

/// Kısayol arayüzde yazı yazılacak bir yer mi açıyor? Öyleyse klavye odağı sayfadan arayüze geçmelidir: gizlenen ya da
/// arkada kalan sayfa odağı tutarsa yazılanlar adres çubuğuna değil sayfaya giderdi.
pub(crate) fn shortcut_needs_ui_focus(key: &str) -> bool {
    matches!(key, "Ctrl+K" | "Ctrl+L" | "Ctrl+T" | "Ctrl+Shift+T" | "Ctrl+H")
}

/// Yakınlaştırma sınırı arayüzdeki basamaklarla aynıdır (%50 - %300); sayı değilse reddedilir.
pub(crate) fn clamp_zoom(factor: f64) -> Option<f64> {
    factor.is_finite().then(|| factor.clamp(0.5, 3.0))
}

pub(crate) const FAVICON_MAX: usize = 64 * 1024;

/// Site simgesi: yalnız PNG ve en çok FAVICON_MAX bayt; arayüze `data:` adresi olarak gider (dış istek yok).
pub(crate) fn favicon_data_url(bytes: &[u8]) -> Option<String> {
    (bytes.len() <= FAVICON_MAX && bytes.starts_with(b"\x89PNG\r\n\x1a\n"))
        .then(|| format!("data:image/png;base64,{}", base64(bytes)))
}

fn base64(bytes: &[u8]) -> String {
    const ABC: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let n = (u32::from(chunk[0]) << 16) | (u32::from(*chunk.get(1).unwrap_or(&0)) << 8) | u32::from(*chunk.get(2).unwrap_or(&0));
        for i in 0..4 {
            out.push(if i <= chunk.len() { ABC[(n >> (18 - 6 * i)) as usize & 63] as char } else { '=' });
        }
    }
    out
}

/// Sayfa metni: görünmez/yön denetim karakterleri ve satır sonu dışı denetim karakterleri silinir, 12 288 ile kesilir.
pub(crate) fn sanitize_text(s: &str) -> String {
    s.chars()
        .filter(|&c| {
            !matches!(c, '\u{200b}'..='\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}' | '\u{feff}')
                && (c == '\n' || !c.is_control())
        })
        .take(TEXT_MAX)
        .collect()
}

/// G5 kararı (YÜKSEK-3): yalnız kullanıcı tıklamasıyla gelen, URL kapısından geçen, sekme başına 2 sn'de 2'yi
/// ve toplam sekme sınırını aşmayan istek arayüze yeni sekme olarak bildirilir; gerisi "popup" engeli.
/// `local`: yerel sekmedeki bağlantı başka yerel sayfayı da açabilir; genel sayfa yerel adres açtıramaz.
pub(crate) fn new_window_decision(user: bool, uri: &str, recent: usize, open_tabs: usize, local: bool) -> Result<tauri::Url, &'static str> {
    if !user {
        return Err("kullanıcı etkileşimi olmayan açılır pencere");
    }
    let target = parse_http_url(uri).or_else(|e| if local { parse_local_url(uri) } else { Err(e) }).map_err(|_| "izin verilmeyen adres")?;
    if recent >= 2 {
        return Err("çok sık açılır pencere");
    }
    if open_tabs >= MAX_TABS {
        return Err("sekme sınırı doldu");
    }
    Ok(target)
}

/// Hata sayfasında (chrome-error://) arayüze son hedef adres gösterilir (ORTA-1).
pub(crate) fn display_url(source: &str, last_target: &str) -> String {
    if source.starts_with("chrome-error:") && !last_target.is_empty() {
        last_target.to_string()
    } else {
        source.to_string()
    }
}

/// Görünürlük değişiminde LRU tazelenir mi: gösterildiğinde ya da görünürken gizlendiğinde (modal) evet.
pub(crate) fn touch_on_visibility(was_visible: bool, visible: bool) -> bool {
    visible || was_visible
}

/// En son kullanılan KEEP_ALIVE sekme dışındaki gizli sekmeler askıya alınır. Girdi: (kimlik, kullanım sırası, görünür).
pub(crate) fn tabs_to_suspend(tabs: &[(String, u64, bool)]) -> Vec<String> {
    let mut v: Vec<_> = tabs.iter().collect();
    v.sort_by_key(|t| std::cmp::Reverse(t.1));
    v.into_iter().skip(KEEP_ALIVE).filter(|t| !t.2).map(|t| t.0.clone()).collect()
}

const EXTRACT_JS: &str = r#"(() => {
  const SKIP = 'input,textarea,select,option,button,script,style,noscript,template,svg,canvas,iframe,[contenteditable],[type="password"],[hidden],[aria-hidden="true"]';
  const MAX = 12288, out = [];
  let n = 0;
  // Invisible text (prompt injection): transparent, tiny font, clipped/zero boxes, off-screen, text-indent.
  const hidden = (c) => {
    const s = getComputedStyle(c);
    if (s.display === 'none' || s.visibility === 'hidden' || s.visibility === 'collapse') return true;
    if (s.color === 'transparent' || s.color === 'rgba(0, 0, 0, 0)' || /^rgba\([^)]*,\s*0(?:\.0+)?\s*\)$/.test(s.color)) return true;
    if (parseFloat(s.opacity) < 0.1 || parseFloat(s.fontSize) < 4) return true;
    if (s.clip !== 'auto' && s.clip !== '') return true;
    if (/^(inset\(\s*(50%|[6-9]\d%|100%)|circle\(\s*0|polygon\(\s*0)/.test(s.clipPath)) return true;
    if (parseFloat(s.textIndent) < -999) return true;
    if (s.display === 'contents') return false;
    const r = c.getBoundingClientRect();
    if ((r.width <= 1 || r.height <= 1) && s.overflow !== 'visible') return true;
    if (r.width === 0 && r.height === 0) return true;
    return r.right + window.scrollX <= 0 || r.bottom + window.scrollY <= 0;
  };
  const walk = (el) => {
    for (const c of el.childNodes) {
      if (n >= MAX) return;
      if (c.nodeType === 3) {
        const t = c.nodeValue.replace(/\s+/g, ' ').trim();
        if (t) { out.push(t); n += t.length + 1; }
      } else if (c.nodeType === 1) {
        if (c.matches(SKIP)) continue;
        if (hidden(c)) continue;
        walk(c);
      }
    }
  };
  if (document.body) walk(document.body);
  const ch = (a, b) => String.fromCharCode(a) + '-' + String.fromCharCode(b);
  const bidi = new RegExp('[' + ch(0x200b, 0x200f) + ch(0x202a, 0x202e) + ch(0x2066, 0x2069) + String.fromCharCode(0xfeff) + ']', 'g');
  return out.join(String.fromCharCode(10)).replace(bidi, '').slice(0, MAX);
})()"#;

/// Görünür şifre alanı tespiti (üst çerçeve): AGENT_SNAPSHOT_JS isPw ile aynı kural
/// (`type=password` veya autocomplete içinde `password`; büyük harf/çoklu token dahil).
const HAS_PASSWORD_JS: &str = r#"(() => {
  const els = document.querySelectorAll('input');
  for (const el of els) {
    const t = (el.type || '').toLowerCase();
    const ac = (el.getAttribute('autocomplete') || '').toLowerCase();
    if (t !== 'password' && !ac.includes('password')) continue;
    if (el.disabled) continue;
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden' || s.visibility === 'collapse') continue;
    const r = el.getBoundingClientRect();
    if (r.width > 2 && r.height > 2) return true;
  }
  return false;
})()"#;

/// H2: yalnız üst çerçeve (window.top === window), origin eşleşmesi ve yerel value setter ile form doldurma.
/// `setAttribute('value', ...)` çağrılmaz, form otomatik gönderilmez, dönüş yalnız durum kodudur.
pub(crate) fn build_fill_js(expected_origin: &str, username: &str, password: &str) -> String {
    let origin_lit = serde_json::to_string(expected_origin).unwrap_or_else(|_| "\"\"".into());
    let user_lit = serde_json::to_string(username).unwrap_or_else(|_| "\"\"".into());
    let pass_lit = serde_json::to_string(password).unwrap_or_else(|_| "\"\"".into());
    format!(
        r#"(() => {{
  const expected = {origin_lit};
  if (window.top !== window || window.location.origin !== expected) return "err:origin_changed";
  const desc = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value");
  if (!desc || typeof desc.set !== "function") return "err:no_setter";
  const setVal = (el, v) => {{
    desc.set.call(el, v);
    el.dispatchEvent(new Event("input", {{ bubbles: true }}));
    el.dispatchEvent(new Event("change", {{ bubbles: true }}));
  }};
  const vis = (el) => {{
    if (!el || el.ownerDocument !== document || el.tagName !== "INPUT" || el.disabled || el.readOnly) return false;
    const s = getComputedStyle(el);
    if (s.display === "none" || s.visibility === "hidden" || s.visibility === "collapse") return false;
    const r = el.getBoundingClientRect();
    return r.width > 2 && r.height > 2;
  }};
  const all = Array.from(document.querySelectorAll("input")).filter(vis);
  const pw = all.find((el) => el.type === "password");
  if (!pw) return "err:no_field";
  const uVal = {user_lit};
  const pVal = {pass_lit};
  let filledUser = false;
  if (uVal) {{
    const isUser = (el) => {{
      if (el === pw || el.type === "password") return false;
      const ac = (el.getAttribute("autocomplete") || "").toLowerCase();
      if (ac.includes("username") || ac.includes("email")) return true;
      return el.type === "email" || el.type === "text" || el.type === "tel";
    }};
    const pool = pw.form ? all.filter((el) => el.form === pw.form) : all;
    const pwIdx = pool.indexOf(pw);
    const before = pwIdx > 0 ? pool.slice(0, pwIdx) : pool;
    const uEl = before.find((el) => {{
      const ac = (el.getAttribute("autocomplete") || "").toLowerCase();
      return isUser(el) && (ac.includes("username") || ac.includes("email") || el.type === "email");
    }}) || before.filter(isUser).pop() || pool.find(isUser);
    if (uEl) {{
      setVal(uEl, uVal);
      filledUser = true;
    }}
  }}
  setVal(pw, pVal);
  return filledUser ? "ok:both" : "ok:password";
}})()"#
    )
}

/// Her belgede (çocuk çerçeveler dahil) sayfa betiklerinden önce çalışan ek JS savunma katmanı (YÜKSEK-1):
/// yerleşik kurucu/prototip getter'larını yükleme anında dondurur, serviceWorker/WebTransport/WebRTC'yi kapatır,
/// yerel/IP/daemon portu hedefli WebSocket'i ve senkron about:blank iframe erişimini engeller.
pub(crate) fn guard_js(allow_local: bool) -> String {
    let port = crate::url::daemon_port();
    let suffixes = crate::url::REBIND_SUFFIXES
        .iter()
        .map(|s| format!("'{s}'"))
        .collect::<Vec<_>>()
        .join(",");
    format!(
        r#"(() => {{
  const defProp = Object.defineProperty;
  const getDesc = Object.getOwnPropertyDescriptor;
  const call = Function.prototype.call;
  const bind = (fn) => call.bind(fn);
  const toLower = bind(String.prototype.toLowerCase);
  const endsWith = bind(String.prototype.endsWith);
  const startsWith = bind(String.prototype.startsWith);
  const replace = bind(String.prototype.replace);
  const reTest = bind(RegExp.prototype.test);
  const NativeURL = window.URL;
  const NativeWS = window.WebSocket;
  if (!NativeURL || !NativeWS) return;
  const uProto = NativeURL.prototype;
  const gProto = bind(getDesc(uProto, 'protocol').get);
  const gHost = bind(getDesc(uProto, 'hostname').get);
  const gPort = bind(getDesc(uProto, 'port').get);
  const gUser = bind(getDesc(uProto, 'username').get);
  const gPass = bind(getDesc(uProto, 'password').get);
  const IpRe = /^[0-9.]+$/;
  const TrimDotRe = /[.]+$/;
  const Suffixes = [{suffixes}];
  const local = (u, base) => {{
    let x;
    try {{ x = new NativeURL('' + u, base); }} catch (_) {{ return true; }}
    const pr = gProto(x);
    if (pr !== 'ws:' && pr !== 'wss:') return true;
    const po = gPort(x);
    if (gUser(x) || gPass(x) || po === '8770' || po === '{port}') return true;
    const h = replace(toLower(gHost(x)), TrimDotRe, '');
    if ({allow_local} && (h === 'localhost' || h === '127.0.0.1' || h === '[::1]')) return false;
    if (!h || h === 'localhost' || endsWith(h, '.localhost') || endsWith(h, '.local')) return true;
    if (reTest(IpRe, h) || startsWith(h, '[')) return true;
    for (let i = 0; i < Suffixes.length; i++) {{
      const d = Suffixes[i];
      if (h === d || endsWith(h, '.' + d)) return true;
    }}
    return false;
  }};
  const install = (win) => {{
    if (!win) return;
    try {{
      if (win.Navigator && win.Navigator.prototype) {{
        defProp(win.Navigator.prototype, 'serviceWorker', {{ value: undefined, writable: false, configurable: false }});
      }}
    }} catch (_) {{}}
    for (const k of ['WebTransport', 'RTCPeerConnection', 'webkitRTCPeerConnection']) {{
      try {{ defProp(win, k, {{ value: undefined, writable: false, configurable: false }}); }} catch (_) {{}}
    }}
    const W = win.WebSocket || NativeWS;
    const G = function WebSocket(u, p) {{
      const base = win.location && win.location.href ? win.location.href : location.href;
      if (local(u, base)) throw new DOMException('Masa: local network WebSocket blocked', 'SecurityError');
      return p === undefined ? new W(u) : new W(u, p);
    }};
    G.prototype = W.prototype;
    for (const k of ['CONNECTING', 'OPEN', 'CLOSING', 'CLOSED']) G[k] = W[k];
    try {{ defProp(win, 'WebSocket', {{ value: G, writable: false, configurable: false }}); }} catch (_) {{}}
  }};
  install(window);
  try {{
    const fp = HTMLIFrameElement && HTMLIFrameElement.prototype;
    const cw = fp && getDesc(fp, 'contentWindow');
    if (cw && cw.get) {{
      const getCw = bind(cw.get);
      defProp(fp, 'contentWindow', {{
        configurable: false,
        get() {{
          const w = getCw(this);
          try {{ if (w && w.WebSocket !== window.WebSocket) install(w); }} catch (_) {{}}
          return w;
        }}
      }});
    }}
  }} catch (_) {{}}
}})()"#
    )
}

/// Chromium ağ katmanı argümanları: tüm `browser-profile` sekmelerinde birebir aynıdır (0x80070057 önlemi).
/// `--host-resolver-rules` Chromium NetworkService'te (`MappedHostResolver`) belge, iframe, `blob:`/`https:` Worker
/// ve WebSocket dahil tüm bağlantılarda hem alan adlarını hem IP literal kalıplarını soket açılmadan keser.
///
/// DÜŞÜK-1 (DNS rebinding): `host-resolver-rules` yalnız ad/IP kalıbını eşler; bilinmeyen bir alan adı A kaydıyla
/// 127.0.0.1'e çözülürse kural göremez ve çözülen adres WebView2'de Rust katmanında denetlenemez (ne
/// `WebResourceRequested` ne `on_navigation` çözülmüş IP'yi verir). Bu yüzden Chromium'un Local Network Access
/// denetimi (`LocalNetworkAccessChecks`: genel siteden yerel/özel adrese istek izin ister; tüm izinler DENY) en iyi
/// çaba katmanı olarak açılır. Runtime sürümü özelliği bilmiyorsa bayrak yok sayılır (kısıt belgelenmiştir): garanti
/// yalnız daemon için vardır (Host+Origin+token denetimi); daemon dışı yerel servisler runtime desteğine bağlıdır.
/// DÜŞÜK-1: genel sayfadan yerel/özel ağa isteği izne bağlayan Chromium özellikleri (en iyi çaba).
const LNA_FEATURES: &str = "LocalNetworkAccessChecks";

/// Yerel sekmelerin ayrı ortamı: `localhost`, `127.0.0.1`, `[::1]` çözülür ama Purrdesk'in kendi portu ad çözümünde de kapalıdır.
/// Aynı profildeki sekmeler aynı ayarla doğmalıdır; port sonradan değişirse istek süzgeci ve koruma betiği güncel portu bilir.
pub(crate) fn local_browser_args() -> String {
    static ARGS: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    ARGS.get_or_init(|| {
        let mut ports = vec![crate::url::DAEMON_PORT, crate::url::daemon_port()];
        ports.dedup();
        let own: Vec<String> = ports
            .iter()
            .flat_map(|p| [format!("MAP localhost:{p} ~NOTFOUND"), format!("MAP 127.0.0.1:{p} ~NOTFOUND"), format!("MAP [::1]:{p} ~NOTFOUND")])
            .collect();
        let mut args = browser_args();
        for r in ["MAP localhost ~NOTFOUND, ", "MAP 127.* ~NOTFOUND, ", "MAP [::1] ~NOTFOUND, ", "MAP ::1 ~NOTFOUND, "] {
            args = args.replacen(r, "", 1);
        }
        args.replacen("--host-resolver-rules=\"", &format!("--host-resolver-rules=\"{}, ", own.join(", ")), 1)
    })
    .clone()
}

pub(crate) fn browser_args() -> String {
    let mut rules = vec![
        "MAP localhost ~NOTFOUND".to_string(),
        "MAP *.localhost ~NOTFOUND".to_string(),
        "MAP *.local ~NOTFOUND".to_string(),
        "MAP 127.* ~NOTFOUND".to_string(),
        "MAP 0.* ~NOTFOUND".to_string(),
        "MAP 10.* ~NOTFOUND".to_string(),
        "MAP 192.168.* ~NOTFOUND".to_string(),
        "MAP 169.254.* ~NOTFOUND".to_string(),
        "MAP 198.18.* ~NOTFOUND".to_string(),
        "MAP 198.19.* ~NOTFOUND".to_string(),
        "MAP 255.255.255.255 ~NOTFOUND".to_string(),
        "MAP [::1] ~NOTFOUND".to_string(),
        "MAP ::1 ~NOTFOUND".to_string(),
        "MAP [::] ~NOTFOUND".to_string(),
        "MAP :: ~NOTFOUND".to_string(),
        "MAP [::ffff:*] ~NOTFOUND".to_string(),
        "MAP ::ffff:* ~NOTFOUND".to_string(),
        "MAP [64:ff9b:*] ~NOTFOUND".to_string(),
        "MAP 64:ff9b:* ~NOTFOUND".to_string(),
    ];
    for i in 16..=31 {
        rules.push(format!("MAP 172.{i}.* ~NOTFOUND"));
    }
    for i in 64..=127 {
        rules.push(format!("MAP 100.{i}.* ~NOTFOUND"));
    }
    for p in ["fc", "fd", "fe8", "fe9", "fea", "feb", "fec", "fed", "fee", "fef", "ff"] {
        rules.push(format!("MAP [{p}*:*] ~NOTFOUND"));
        rules.push(format!("MAP {p}*:* ~NOTFOUND"));
    }
    for d in crate::url::REBIND_SUFFIXES {
        rules.push(format!("MAP {d} ~NOTFOUND"));
        rules.push(format!("MAP *.{d} ~NOTFOUND"));
    }
    format!(
        "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection --enable-features={LNA_FEATURES} --host-resolver-rules=\"{}\"",
        rules.join(", ")
    )
}

/// YÜKSEK-2: çocuk sekmeden `http://tauri.localhost/*` erişimini ve `Access-Control-Allow-Origin` başlığını sıfırlar.
pub(crate) fn block_tauri_protocol_response(resp: &mut tauri::http::Response<std::borrow::Cow<'static, [u8]>>) {
    *resp.status_mut() = tauri::http::StatusCode::FORBIDDEN;
    resp.headers_mut().clear();
    *resp.body_mut() = std::borrow::Cow::Borrowed(&[]);
}

pub(crate) fn hook_timeout(warm: bool) -> Duration {
    if warm {
        HOOK_TIMEOUT
    } else {
        HOOK_TIMEOUT_FIRST
    }
}

/// saha(e): sekme açılamama nedenini arayüz etiketine çevirir (`[tarayici:<neden>]`). Teknik kod yalnız loga yazılır;
/// arayüz etiketi okuyup sade TR/EN metni seçer. `created == false`: WebView2 denetimi hiç oluşturulamadı.
pub(crate) fn mount_error_tag(raw: &str, created: bool) -> &'static str {
    if !created {
        "[tarayici:webview2-yok] WebView2 başlatılamadı"
    } else if raw.to_ascii_lowercase().contains("0x80004002") {
        // E_NOINTERFACE: ICoreWebView2_18/_22 yok, yani WebView2 Runtime bu güvenlik kancaları için fazla eski.
        "[tarayici:webview2-eski] WebView2 sürümü eski"
    } else if raw == HOOK_TIMEOUT_MSG {
        "[tarayici:zaman-asimi] tarayıcı zamanında açılmadı"
    } else {
        "[tarayici:kanca] tarayıcı güvenlik kancaları kurulamadı"
    }
}

const HOOK_TIMEOUT_MSG: &str = "kanca kurulumu zaman aşımı";

/// ORTA-1: kapanış sırasında yeni sekme eklenemez.
pub(crate) fn can_insert_tab(closing: bool, duplicate: bool, len: usize) -> Result<(), &'static str> {
    if closing {
        Err("uygulama kapanıyor")
    } else if duplicate || len >= MAX_TABS {
        Err("sekme zaten açılıyor ya da sınır doldu")
    } else {
        Ok(())
    }
}

/// ORTA-1: `ExitRequested` (`code == None` tepsisiz X kapanışı dahil) açık sekme varsa ilk seferde 500 ms flush başlatır.
pub(crate) fn begin_shutdown(has_tabs: bool, closing: &AtomicBool, code: Option<i32>) -> Option<i32> {
    (!closing.swap(true, Ordering::SeqCst) && has_tabs).then(|| code.unwrap_or(0))
}

#[derive(Serialize, Clone)]
#[serde(rename_all = "camelCase")]
struct StatePayload {
    page_id: String,
    url: String,
    title: String,
    loading: bool,
    can_go_back: bool,
    can_go_forward: bool,
    error: Option<String>,
}

#[derive(Serialize, Clone)]
#[serde(rename_all = "camelCase")]
struct BlockedPayload<'a> {
    page_id: &'a str,
    kind: &'static str,
    url: String,
    reason: &'static str,
}

/// Sekmenin ikincil durumu (ipc.ts `masa://browser-detail`): yalnız değişen alan gönderilir.
#[derive(Serialize, Clone, Default)]
#[serde(rename_all = "camelCase")]
struct DetailPayload {
    page_id: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    favicon: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    audible: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    muted: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    zoom: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    focused: Option<bool>,
}

fn emit_blocked(app: &AppHandle, page_id: &str, kind: &'static str, url: &str, reason: &'static str) {
    let url: String = url.chars().take(2048).collect();
    let _ = app.emit_to("main", EV_BLOCKED, BlockedPayload { page_id, kind, url, reason });
}

struct Tab {
    webview: Webview,
    incognito: bool,
    /// Bu bilgisayardaki geliştirme sayfası (ayrı WebView2 ortamı).
    local: bool,
    rect: LRect,
    visible: bool,
    used: u64,
    loading: Arc<AtomicBool>,
    /// B2-R1: kasa doldurması veya görünür şifre alanı görüldü; ajan ekran görüntüsü yasak.
    password_seen: Arc<AtomicBool>,
}

const SCREENSHOT_FORBIDDEN: &str = "screenshot_forbidden: şifre alanı içeren sayfada ajan ekran görüntüsü yasak";

fn strip_fragment(url: &str) -> &str {
    url.split('#').next().unwrap_or(url)
}

/// Gezinme tamamlanamadıysa arayüzün okunur hata kartı (`metin/tarayici.ts`) için taşıyıcı ileti; iptal edilen
/// gezinme hata değildir. Biçim `sayfa yüklenemedi (<WebView2 WebErrorStatus>)` sözleşmesidir; ham kod kartta gösterilmez.
fn navigation_error_message(ok: bool, status: i32, cancelled: i32) -> Option<String> {
    (!ok && status != cancelled).then(|| format!("sayfa yüklenemedi ({status})"))
}

/// Gerçek belge değişimi mi (hash-only gezinme değil)? password_seen yalnız bu durumda sıfırlanır.
fn navigation_resets_password_seen(prev: &str, new: &str) -> bool {
    strip_fragment(prev) != strip_fragment(new)
}

fn screenshot_forbidden(password_seen: bool, live_has_password: bool) -> bool {
    password_seen || live_has_password
}

#[derive(Default)]
pub(crate) struct Browser {
    tabs: Mutex<HashMap<String, Tab>>,
    tick: AtomicU64,
    closing: AtomicBool,
    /// saha(e): en az bir sekme kancaları başarıyla kurdu (profil hazır).
    warm: AtomicBool,
}

impl Browser {
    fn lock(&self) -> std::sync::MutexGuard<'_, HashMap<String, Tab>> {
        self.tabs.lock().unwrap_or_else(|e| e.into_inner())
    }

    fn webview(&self, page_id: &str) -> Result<Webview, String> {
        self.lock().get(page_id).map(|t| t.webview.clone()).ok_or_else(|| "sekme yok".to_string())
    }

    fn non_incognito_webview(&self, page_id: &str) -> Result<Webview, String> {
        let tabs = self.lock();
        let tab = tabs.get(page_id).ok_or_else(|| "sekme yok".to_string())?;
        if tab.incognito {
            return Err("kayıtsız sekmede ajan işlemi yasak".into());
        }
        if !tab.visible {
            com::resume(&tab.webview);
        }
        Ok(tab.webview.clone())
    }

    fn password_seen_flag(&self, page_id: &str) -> Result<Arc<AtomicBool>, String> {
        self.lock()
            .get(page_id)
            .map(|t| t.password_seen.clone())
            .ok_or_else(|| "sekme yok".to_string())
    }

    fn next_tick(&self) -> u64 {
        self.tick.fetch_add(1, Ordering::SeqCst) + 1
    }
}

fn window_logical_size(app: &AppHandle) -> Option<(f64, f64)> {
    let w = main_window(app)?;
    if w.is_minimized().unwrap_or(false) {
        return None;
    }
    let s = w.inner_size().ok()?.to_logical::<f64>(w.scale_factor().ok()?);
    Some((s.width, s.height))
}

/// Kayıtlı dikdörtgeni pencereye kıstırıp uygular; sığmıyorsa ya da gizliyse native görünümü gizler.
fn apply_layout(app: &AppHandle, webview: &Webview, rect: LRect, visible: bool) {
    match window_logical_size(app).and_then(|(w, h)| clamp_rect(rect, w, h)) {
        Some(r) => {
            let _ = webview.set_bounds(Rect {
                position: LogicalPosition::new(r.x, r.y).into(),
                size: LogicalSize::new(r.w, r.h).into(),
            });
            let _ = if visible { webview.show() } else { webview.hide() };
        }
        None => {
            let _ = webview.hide();
        }
    }
}

fn apply_suspension(state: &Browser) {
    let (list, webviews): (Vec<_>, HashMap<_, _>) = {
        let tabs = state.lock();
        (
            tabs.iter().map(|(id, t)| (id.clone(), t.used, t.visible)).collect(),
            tabs.iter().map(|(id, t)| (id.clone(), t.webview.clone())).collect(),
        )
    };
    for id in tabs_to_suspend(&list) {
        if let Some(wv) = webviews.get(&id) {
            com::suspend(wv);
        }
    }
}

/// Tek fabrika: aynı `data_directory`'yi paylaşan tüm sekmeler birebir aynı ortam ayarlarıyla doğar (0x80070057 önlemi).
fn build_browser_webview(app: &AppHandle, label: &str, incognito: bool, page_id: &str, local: bool) -> Result<WebviewBuilder<tauri::Wry>, String> {
    let dir = env()?.data.join("runtime").join(if local { "browser-profile-local" } else { "browser-profile" });
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let (nav_app, nav_id) = (app.clone(), page_id.to_string());
    let (dl_app, dl_id) = (app.clone(), page_id.to_string());
    let redirects = Mutex::new(VecDeque::<Instant>::new());
    let blank = tauri::Url::parse("about:blank").map_err(|e| e.to_string())?;
    let args = if local { local_browser_args() } else { browser_args() };
    Ok(WebviewBuilder::new(label, WebviewUrl::External(blank))
        .data_directory(dir)
        .additional_browser_args(&args)
        .incognito(incognito)
        .general_autofill_enabled(false)
        .browser_extensions_enabled(false)
        .devtools(false)
        .disable_drag_drop_handler()
        // Doğarken klavye odağını almaz: Ctrl+T sonrası adres kutusuna yazılanlar sayfaya gitmesin. Odağı arayüz verir (browser_focus).
        .focused(false)
        .background_color(Color(10, 10, 10, 255))
        .on_web_resource_request(|_, resp| block_tauri_protocol_response(resp))
        .on_navigation(move |u| {
            if !is_allowed_navigation(u.as_str(), local) {
                // Yerel sayfadan genel siteye giden bağlantı, korumaları tam olan normal bir sekmede açılır.
                if local && parse_http_url(u.as_str()).is_ok() {
                    let _ = nav_app.emit_to("main", EV_NEW_TAB, serde_json::json!({ "fromPageId": nav_id, "url": u.as_str(), "background": false }));
                    return false;
                }
                emit_blocked(&nav_app, &nav_id, "navigation", u.as_str(), "izin verilmeyen adres");
                return false;
            }
            // G8f: 3 sn'de 10'dan fazla gezinme (yönlendirme döngüsü) kesilir.
            let mut q = redirects.lock().unwrap_or_else(|e| e.into_inner());
            let now = Instant::now();
            q.retain(|t| now.duration_since(*t) < Duration::from_secs(3));
            q.push_back(now);
            if q.len() > 10 {
                emit_blocked(&nav_app, &nav_id, "navigation", u.as_str(), "yönlendirme döngüsü");
                return false;
            }
            true
        })
        .on_new_window(|_, _| NewWindowResponse::Deny)
        .on_download(move |_, ev| {
            if let DownloadEvent::Requested { url, .. } = ev {
                emit_blocked(&dl_app, &dl_id, "download", url.as_str(), "indirme engellendi");
            }
            false
        }))
}

#[allow(clippy::too_many_arguments)]
#[tauri::command]
pub(crate) async fn browser_mount(
    caller: Webview,
    app: AppHandle,
    state: State<'_, Browser>,
    page_id: String,
    url: String,
    incognito: bool,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
    visible: bool,
) -> Result<String, String> {
    ensure_main_webview(caller.label())?;
    check_page_id(&page_id)?;
    if state.closing.load(Ordering::SeqCst) {
        return Err("uygulama kapanıyor".into());
    }
    let local = parse_local_url(&url).is_ok();
    let target = parse_page_url(&url, local)?;
    let rect = LRect { x, y, w: width, h: height };
    let existing = state.lock().get(&page_id).map(|t| (t.webview.clone(), t.incognito));
    if let Some((wv, was_incognito)) = existing {
        if was_incognito != incognito {
            return Err("kayıtsız bayrağı sonradan değiştirilemez".into());
        }
        return set_layout(&app, &state, &page_id, Some(rect), Some(visible)).map(|_| wv.label().to_string());
    }
    if state.lock().len() >= MAX_TABS {
        return Err(format!("en çok {MAX_TABS} tarayıcı sekmesi açılabilir"));
    }
    let win = main_window(&app).ok_or("ana pencere yok")?;
    let label = next_label();
    let builder = build_browser_webview(&app, &label, incognito, &page_id, local)?;
    let initial = window_logical_size(&app).and_then(|(w, h)| clamp_rect(rect, w, h));
    let r = initial.unwrap_or(LRect { x: 0.0, y: 0.0, w: MIN_SIDE, h: MIN_SIDE });
    let wv = win
        .add_child(builder, LogicalPosition::new(r.x, r.y), LogicalSize::new(r.w, r.h))
        .map_err(|e| {
            crate::daemon::log(&format!("tarayıcı sekmesi açılmadı (WebView2 oluşturma): {e}"));
            mount_error_tag(&e.to_string(), false).to_string()
        })?;
    if !(visible && initial.is_some()) {
        let _ = wv.hide();
    }
    // YÜKSEK-2: sekme about:blank ile doğar; tüm kancalar kurulup doğrulanmadan hedefe gidilmez (fail-closed).
    let loading = Arc::new(AtomicBool::new(true));
    let password_seen = Arc::new(AtomicBool::new(false));
    let (tx, rx) = std::sync::mpsc::channel();
    com::install_hooks(&wv, app.clone(), page_id.clone(), local, loading.clone(), password_seen.clone(), tx);
    let wait = hook_timeout(state.warm.load(Ordering::SeqCst));
    let hooked = tauri::async_runtime::spawn_blocking(move || rx.recv_timeout(wait))
        .await
        .map_err(|e| e.to_string())
        .and_then(|r| r.unwrap_or_else(|_| Err(HOOK_TIMEOUT_MSG.into())));
    if let Err(e) = hooked {
        let _ = wv.close();
        crate::daemon::log(&format!("tarayıcı sekmesi açılmadı (kanca, {} sn): {e}", wait.as_secs()));
        return Err(mount_error_tag(&e, true).into());
    }
    state.warm.store(true, Ordering::SeqCst);
    let used = state.next_tick();
    let insert_err = {
        let mut tabs = state.lock();
        match can_insert_tab(state.closing.load(Ordering::SeqCst), tabs.contains_key(&page_id), tabs.len()) {
            Ok(()) => {
                tabs.insert(page_id.clone(), Tab {
                    webview: wv.clone(), incognito, local, rect, visible, used, loading, password_seen,
                });
                None
            }
            Err(e) => Some(e),
        }
    };
    if let Some(e) = insert_err {
        let _ = wv.close(); // eşzamanlı ikinci mount veya kapanış yarışı: yetim webview bırakma
        return Err(e.into());
    }
    if let Err(e) = wv.navigate(target) {
        state.lock().remove(&page_id);
        let _ = wv.close();
        return Err(e.to_string());
    }
    apply_suspension(&state);
    Ok(label)
}

fn set_layout(app: &AppHandle, state: &Browser, page_id: &str, rect: Option<LRect>, visible: Option<bool>) -> Result<(), String> {
    let (wv, r, v) = {
        let mut tabs = state.lock();
        let t = tabs.get_mut(page_id).ok_or("sekme yok")?;
        if let Some(r) = rect {
            t.rect = r;
        }
        if let Some(v) = visible {
            // ORTA-3: gösterilen ya da az önce görünürken gizlenen (üst katman açıldı) sekme en sıcak kalır.
            if touch_on_visibility(t.visible, v) {
                t.used = state.next_tick();
            }
            t.visible = v;
        }
        (t.webview.clone(), t.rect, t.visible)
    };
    apply_layout(app, &wv, r, v);
    if visible.is_some() {
        apply_suspension(state);
    }
    Ok(())
}

#[tauri::command]
pub(crate) async fn browser_navigate(caller: Webview, state: State<'_, Browser>, page_id: String, url: String) -> Result<String, String> {
    ensure_main_webview(caller.label())?;
    // Yerel ve genel sayfalar ayrı ortamda yaşar: tür değişecekse arayüz sekmeyi kapatıp yeniden açar.
    let local = state.lock().get(&page_id).is_some_and(|t| t.local);
    let target = parse_page_url(&url, local)?;
    state.webview(&page_id)?.navigate(target.clone()).map_err(|e| e.to_string())?;
    Ok(target.to_string())
}

#[tauri::command]
pub(crate) async fn browser_go_back(caller: Webview, state: State<'_, Browser>, page_id: String) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    com::history(&state.webview(&page_id)?, false)
}

#[tauri::command]
pub(crate) async fn browser_go_forward(caller: Webview, state: State<'_, Browser>, page_id: String) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    com::history(&state.webview(&page_id)?, true)
}

#[tauri::command]
pub(crate) async fn browser_reload(caller: Webview, state: State<'_, Browser>, page_id: String) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    state.webview(&page_id)?.reload().map_err(|e| e.to_string())
}

/// Süren gezinmeyi ve indirmeleri keser (araç çubuğundaki Durdur).
#[tauri::command]
pub(crate) async fn browser_stop(caller: Webview, state: State<'_, Browser>, page_id: String) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    com::stop(&state.webview(&page_id)?)
}

#[allow(clippy::too_many_arguments)]
#[tauri::command]
pub(crate) async fn browser_set_bounds(
    caller: Webview,
    app: AppHandle,
    state: State<'_, Browser>,
    page_id: String,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    set_layout(&app, &state, &page_id, Some(LRect { x, y, w: width, h: height }), None)
}

#[tauri::command]
pub(crate) async fn browser_set_visible(caller: Webview, app: AppHandle, state: State<'_, Browser>, page_id: String, visible: bool) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    set_layout(&app, &state, &page_id, None, Some(visible))
}

#[tauri::command]
pub(crate) async fn browser_set_muted(caller: Webview, state: State<'_, Browser>, page_id: String, muted: bool) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    com::set_muted(&state.webview(&page_id)?, muted)
}

/// Görünür düz metin (G10.3). Kayıtsız sekmede paylaşım kilitlidir; 5 sn'de yanıt gelmezse hata.
/// Klavye odağını sayfaya verir (adres girilince, sekme fareyle seçilince).
#[tauri::command]
pub(crate) async fn browser_focus(caller: Webview, state: State<'_, Browser>, page_id: String) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    let (wv, visible) = {
        let tabs = state.lock();
        let t = tabs.get(&page_id).ok_or("sekme yok")?;
        (t.webview.clone(), t.visible)
    };
    if !visible {
        return Ok(()); // gizli sayfa odağı alırsa klavye görünmeyen bir yere yazar
    }
    wv.set_focus().map_err(|e| e.to_string())
}

#[tauri::command]
pub(crate) async fn browser_set_zoom(caller: Webview, state: State<'_, Browser>, page_id: String, factor: f64) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    let factor = clamp_zoom(factor).ok_or("geçersiz yakınlaştırma")?;
    state.webview(&page_id)?.set_zoom(factor).map_err(|e| e.to_string())
}

/// Üst katman açılırken arayüzün sayfanın yerine koyacağı JPEG. Yalnız arayüzün belleğinde durur; ajanlara verilmez
/// (onların yolu `browser_agent_screenshot`). Şifre alanı görülen sayfada ve gizli sekmede verilmez.
#[tauri::command]
pub(crate) async fn browser_still(caller: Webview, state: State<'_, Browser>, page_id: String) -> Result<String, String> {
    ensure_main_webview(caller.label())?;
    check_page_id(&page_id)?;
    let wv = {
        let tabs = state.lock();
        let t = tabs.get(&page_id).ok_or("sekme yok")?;
        if !t.visible || t.password_seen.load(Ordering::SeqCst) {
            return Err("resim alınmaz".into());
        }
        t.webview.clone()
    };
    com::capture_still_jpeg(&wv).await
}

#[tauri::command]
pub(crate) async fn browser_extract_text(caller: Webview, state: State<'_, Browser>, page_id: String) -> Result<String, String> {
    ensure_main_webview(caller.label())?;
    let (wv, incognito) = state.lock().get(&page_id).map(|t| (t.webview.clone(), t.incognito)).ok_or("sekme yok")?;
    if incognito {
        return Err("kayıtsız sekmede paylaşım kapalı".into());
    }
    let (tx, rx) = std::sync::mpsc::channel();
    wv.eval_with_callback(EXTRACT_JS, move |json| {
        let _ = tx.send(json);
    })
    .map_err(|e| e.to_string())?;
    let json = tauri::async_runtime::spawn_blocking(move || rx.recv_timeout(Duration::from_secs(5)))
        .await
        .map_err(|e| e.to_string())?
        .map_err(|_| "sayfa metni alınamadı".to_string())?;
    let text: String = serde_json::from_str(&json).unwrap_or_default();
    Ok(sanitize_text(&text))
}

/// Üst çerçevede görünür şifre alanı var mı (bilgi rozeti + B2-R1 screenshot kilidi).
#[tauri::command]
pub(crate) async fn browser_has_password_field(caller: Webview, state: State<'_, Browser>, page_id: String) -> Result<bool, String> {
    ensure_main_webview(caller.label())?;
    let (wv, pseen) = {
        let tabs = state.lock();
        let tab = tabs.get(&page_id).ok_or_else(|| "sekme yok".to_string())?;
        (tab.webview.clone(), tab.password_seen.clone())
    };
    let (tx, rx) = std::sync::mpsc::channel();
    wv.eval_with_callback(HAS_PASSWORD_JS, move |json| {
        let _ = tx.send(json);
    })
    .map_err(|e| e.to_string())?;
    let json = tauri::async_runtime::spawn_blocking(move || rx.recv_timeout(Duration::from_secs(2)))
        .await
        .map_err(|e| e.to_string())?
        .map_err(|_| "şifre alanı denetlenemedi".to_string())?;
    let found = serde_json::from_str::<bool>(&json).unwrap_or(false);
    if found {
        pseen.store(true, Ordering::SeqCst);
    }
    Ok(found)
}

#[derive(Serialize, Clone, Debug, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub(crate) struct BrowserFillResult {
    pub cancelled: bool,
    pub filled_username: bool,
    pub filled_password: bool,
    pub site: String,
}

fn check_entry_id(id: &str) -> Result<(), String> {
    let ok = (1..=64).contains(&id.len()) && id.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'));
    if ok {
        Ok(())
    } else {
        Err("geçersiz kayıt kimliği".into())
    }
}

/// H2: kasadaki şifreyi gerçek kullanıcı onayıyla (K1) yalnız onaylı https üst çerçevesindeki forma doldurur.
/// Şifre UI/WS/MCP/log katmanına hiç girmez; TOCTOU için onay öncesi ve sonrası COM Source() doğrulanır.
#[tauri::command]
#[allow(clippy::too_many_arguments)] // Tauri komutu: her alan arayüzün gönderdiği bir değerdir
pub(crate) async fn browser_kasa_fill(
    caller: Webview,
    app: AppHandle,
    state: State<'_, Browser>,
    page_id: String,
    entry_id: String,
    entry_host: String,
    label: String,
    quiet: Option<bool>,
) -> Result<BrowserFillResult, String> {
    ensure_main_webview(caller.label())?;
    check_page_id(&page_id)?;
    check_entry_id(&entry_id)?;
    let (wv, visible, loading, pseen) = state
        .lock()
        .get(&page_id)
        .map(|t| (t.webview.clone(), t.visible, t.loading.clone(), t.password_seen.clone()))
        .ok_or("sekme yok")?;
    if !visible {
        return Err("gizli sekmeye şifre doldurulamaz".into());
    }
    let (src1, origin1, host1) = com::current_https_source(&wv, &loading).await?;
    let app_for_confirm = app.clone();
    let entry_id_c = entry_id.clone();
    let host1_c = host1.clone();
    let origin1_c = origin1.clone();
    let secret = tauri::async_runtime::spawn_blocking(move || {
        crate::kasa::confirm_and_fetch_fill(&app_for_confirm, &entry_id_c, &src1, (&origin1_c, &host1_c), &entry_host, &label, quiet == Some(true))
    })
    .await
    .map_err(|e| e.to_string())??;
    let Some(secret) = secret else {
        return Ok(BrowserFillResult { cancelled: true, filled_username: false, filled_password: false, site: host1 });
    };
    let (_src2, origin2, _host2) = com::current_https_source(&wv, &loading).await?;
    if origin2 != origin1 {
        drop(secret);
        return Err("sayfa adresi onay sırasında değişti; doldurma iptal edildi".into());
    }
    let site = secret.site.clone();
    let mut js = build_fill_js(&origin1, &secret.username, &secret.password);
    drop(secret);
    let (tx, rx) = std::sync::mpsc::channel();
    let eval_res = wv.eval_with_callback(&js, move |json| {
        let _ = tx.send(json);
    });
    crate::kasa::wipe_string(&mut js);
    eval_res.map_err(|e| e.to_string())?;
    let raw = tauri::async_runtime::spawn_blocking(move || rx.recv_timeout(Duration::from_secs(5)))
        .await
        .map_err(|e| e.to_string())?
        .map_err(|_| "form doldurma zaman aşımı".to_string())?;
    let status: String = serde_json::from_str(&raw).unwrap_or_default();
    match status.as_str() {
        "ok:both" => {
            pseen.store(true, Ordering::SeqCst);
            Ok(BrowserFillResult { cancelled: false, filled_username: true, filled_password: true, site })
        }
        "ok:password" => {
            pseen.store(true, Ordering::SeqCst);
            Ok(BrowserFillResult { cancelled: false, filled_username: false, filled_password: true, site })
        }
        "err:no_field" => Err("sayfanın üst çerçevesinde görünür şifre alanı bulunamadı".into()),
        "err:origin_changed" => Err("sayfa adresi doldurma sırasında değişti; işlem iptal edildi".into()),
        _ => Err("form doldurulamadı".into()),
    }
}

/// v0.3 (6): Erişilebilirlik/snapshot tabanlı ref numaralı sayfa özeti (üst çerçeve ve aynı sitenin çerçeveleri, gizli öğe atlanır,
/// şifre alanlarının değeri ASLA okunmaz).
pub(crate) const AGENT_SNAPSHOT_JS: &str = r##"(() => {
  try {
    if (window.top !== window) return "";
    // Aynı siteye ait çerçeveler (iframe, frame) sayfanın parçası sayılır; başka sitenin çerçevesine tarayıcı izin vermez.
    const docs = [document];
    let closed = 0;
    const vis = (el) => {
      if (!el || !el.isConnected) return false;
      if (el.getAttribute && el.getAttribute("aria-hidden") === "true") return false;
      const st = getComputedStyle(el);
      if (!st || st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity) === 0) return false;
      const r = el.getBoundingClientRect();
      return r.width >= 2 && r.height >= 2;
    };
    const isPw = (el) => {
      if (!el) return false;
      const t = (el.type || "").toLowerCase();
      const ac = (el.getAttribute && (el.getAttribute("autocomplete") || "").toLowerCase()) || "";
      // __masaPw: ajanın şifre yazdığı kutu; "şifreyi göster" türünü değiştirse de içeriği verilmez.
      return t === "password" || ac.includes("password") || !!el.__masaPw;
    };
    const clean = (s) => String(s || "").replace(/\s+/g, " ").trim().slice(0, 120);
    // Yazısı olmayan düğmenin adı: içindeki resmin ya da simgenin adı, o da yoksa simge sınıfı ve kimliği.
    const pictured = (el) => {
      if (!el.querySelector) return "";
      const pic = el.querySelector("img[alt]:not([alt='']),svg title,[aria-label],[title]");
      const said = pic && clean(pic.getAttribute("alt") || pic.getAttribute("aria-label") || pic.getAttribute("title") || pic.textContent);
      if (said) return said;
      const use = el.querySelector("use");
      const hint = [use && (use.getAttribute("href") || use.getAttribute("xlink:href") || "").split("#")[1], el.getAttribute("data-testid"), el.id,
        ...[el, ...el.querySelectorAll("i,span,svg")].map((x) => (/(?:^|\s)(?:fa|bi|mdi|ti|icon|glyphicon|lucide)-([a-z][a-z-]{2,})/.exec(x.getAttribute("class") || "") || [])[1])].find((x) => x && x.length > 1);
      return hint ? clean("simge: " + hint) : "";
    };
    // Öğenin ekrandaki yeri: çerçevenin içindeyse çerçevelerin kendi yeri eklenir.
    const placeOf = (el) => {
      const r = el.getBoundingClientRect();
      let top = r.top;
      for (let w = el.ownerDocument.defaultView; w && w !== window && w.frameElement; w = w.parent) top += w.frameElement.getBoundingClientRect().top;
      return { top, bottom: top + r.height };
    };
    for (let i = 0; i < docs.length && docs.length < 12; i++) {
      for (const f of docs[i].querySelectorAll("iframe,frame")) {
        if (!vis(f)) continue;
        let d = null;
        try { d = f.contentDocument; } catch (_) {}
        if (d && d.body) docs.push(d); else closed++;
      }
    }
    const labelOf = (el) => {
      const document = el.getRootNode && el.getRootNode().querySelector ? el.getRootNode() : el.ownerDocument;
      const al = el.getAttribute && el.getAttribute("aria-label");
      if (al) return clean(al);
      if (el.id) {
        try {
          const lb = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
          if (lb) return clean(lb.innerText);
        } catch (_) {}
      }
      const by = el.getAttribute && el.getAttribute("aria-labelledby");
      if (by) {
        const t = clean(by.split(/\s+/).map((id) => ((document.getElementById && document.getElementById(id)) || {}).textContent || "").join(" "));
        if (t) return t;
      }
      const field = /^(input|select|textarea)$/i.test(el.tagName);
      const wrap = el.closest && field ? el.closest("label") : null;
      // Eski tip form: etiket yoktur, adı soldaki tablo hücresinde ya da hemen önündeki yazıdadır.
      const beside = () => {
        if (!field || /^(submit|button|reset|image)$/i.test(el.type || "")) return "";
        const cell = el.closest("td,th,dd"), left = cell && cell.previousElementSibling, before = el.previousSibling;
        const near = before && before.nodeType === 3 ? clean(before.textContent) : before && /^(span|b|strong|font|label|p)$/i.test(before.nodeName) ? clean(before.textContent) : "";
        return near || (left && !left.querySelector("input,select,textarea") ? clean(left.textContent) : "");
      };
      const button = /^(submit|button|reset|image)$/i.test(el.type || "") && el.getAttribute("value");
      return (/^select$/i.test(el.tagName) ? "" : clean(el.innerText)) || clean(button || (wrap && wrap.innerText) || el.placeholder || el.alt || el.title) || pictured(el) || beside() || clean(el.name);
    };
    // Kullanıcının bu sayfada son tuş vuruşu: ajan onun yazdığı sırada odağı başka alana almaz (build_agent_act_js).
    if (!window.__masaUser) {
      window.__masaUser = { t: 0 };
    }
    const typed = (e) => { if (e.isTrusted && Date.now() > (window.__masaUser.agent || 0)) window.__masaUser.t = Date.now(); };
    for (const d of docs) if (!d.__masaKeys) { d.__masaKeys = 1; d.addEventListener("keydown", typed, true); }
    // Öğe, belge durdukça hep aynı numarayı taşır: ajan her adımdan sonra sayfayı baştan okumak zorunda kalmaz.
    const ids = window.__masaIds || (window.__masaIds = new WeakMap());
    let refs = Array.isArray(window.__masaRefs) && window.__masaRefs.length < 9000 ? window.__masaRefs : [];
    refs.forEach((el, i) => { if (el && !(el.isConnected && docs.includes(el.ownerDocument))) refs[i] = null; });
    if (!refs.some(Boolean)) refs = []; // sayfanın tamamı değişti: numaralar baştan
    const refOf = (el) => {
      const old = ids.get(el);
      if (old && refs[old - 1] === el) return old;
      const n = refs.push(el);
      ids.set(el, n);
      return n;
    };
    let listed = 0;
    const lines = [];
    const cleanUrl = (location.origin || "") + (location.pathname || "");
    lines.push("URL: " + cleanUrl);
    lines.push("#belge " + (window.__masaDoc || (window.__masaDoc = Math.random().toString(36).slice(2, 10))));
    lines.push("Başlık: " + clean(document.title));
    const scroller = (d) => {
      const w = d.defaultView, doc = d.scrollingElement || d.documentElement;
      if (doc.scrollHeight > w.innerHeight + 40 || !d.elementFromPoint) return doc;
      for (let e = d.elementFromPoint(w.innerWidth / 2, w.innerHeight / 2); e && e !== d.body; e = e.parentElement) {
        const inner = docs.find((x) => x !== d && x.defaultView.frameElement === e);
        if (inner) return scroller(inner);
        if (e.scrollHeight > e.clientHeight + 40 && /auto|scroll/.test(getComputedStyle(e).overflowY)) return e;
      }
      return doc;
    };
    const root = scroller(document);
    const own = root.ownerDocument;
    const tall = root === (own.scrollingElement || own.documentElement) ? own.defaultView.innerHeight : root.clientHeight;
    const span = Math.max(1, root.scrollHeight - tall);
    if (root.scrollHeight > tall + 40) lines.push("Kaydırma: %" + Math.min(100, Math.round(root.scrollTop / span * 100)));
    if (window.__masaSaid) {
      lines.push("Sayfa bir kutuda şunu dedi: " + window.__masaSaid.join(" | "));
      delete window.__masaSaid;
    }
    if (closed) lines.push("Not: sayfada başka siteden " + closed + " çerçeve var, içleri okunamaz");
    const sel = 'h1,h2,h3,a[href],button,input,textarea,select,summary,[role="button"],[role="link"],[role="textbox"],[role="combobox"],[role="checkbox"],[role="switch"],[role="radio"],[role="tab"],[role="option"],[role="menuitem"],[contenteditable="true"]';
    // Açık gölge ağacı (web bileşeni) da taranır; bileşenin öğeleri bulunduğu belgenin sonuna eklenir.
    // Düğme gibi duran ama öyle yazılmamış öğe (onclick'li hücre, imleci el olan kutu): en dıştaki alınır, içinde gerçek düğme varsa atlanır.
    const roots = [];
    const pick = (r, deep) => {
      const out = Array.from(r.querySelectorAll(sel)).slice(0, 4000);
      const all = Array.from(r.querySelectorAll("*")).slice(0, 20000);
      for (const h of all) {
        if (h.shadowRoot && deep < 5) { roots.push(h.shadowRoot); out.push(...pick(h.shadowRoot, deep + 1)); }
        if (!/^(a|div|span|li|td|tr|img|i|svg|p|b)$/i.test(h.tagName)) continue;
        const click = h.hasAttribute("onclick");
        if (!click) {
          if (getComputedStyle(h).cursor !== "pointer" || (h.parentElement && getComputedStyle(h.parentElement).cursor === "pointer")) continue;
        }
        if (!h.closest(sel + ",label") && !h.querySelector(sel)) out.push(h);
      }
      return out;
    };
    // Süslü onay kutusu: asıl kutu saydam ya da gizlidir, görünen etiketidir.
    const faced = (el) => vis(el) || (/^(checkbox|radio)$/i.test(el.type || "") && Array.from(el.labels || []).some(vis));
    const shown = docs.flatMap((d) => pick(d, 0)).slice(0, 5000).filter(faced);
    // Önce ekranda duranlar: uzun sayfada kaydırıp yeniden özetleyince sıradaki öğeler de numara alır.
    const onScreen = (el) => { const r = placeOf(el); return r.bottom > 0 && r.top < innerHeight; };
    const near = shown.filter(onScreen);
    const nodes = near.concat(shown.filter((el) => !near.includes(el)));
    let used = 0, left = 0;
    for (let i = 0; i < nodes.length; i++) {
      const el = nodes[i];
      if (listed >= 120 || used > 6500) { left = nodes.length - i; break; }
      let line = "";
      const tag = (el.tagName || "").toLowerCase();
      if (i === near.length && i > 0) lines.push("(ekranın dışında kalanlar)");
      if (tag === "h1" || tag === "h2" || tag === "h3") {
        const txt = clean(el.innerText);
        if (txt) { line = "# " + tag + ": " + txt; lines.push(line); used += line.length; }
        continue;
      }
      const type = (el.type || "").toLowerCase();
      if (tag === "input" && type === "hidden") continue;
      const idx = refOf(el);
      listed++;
      const ref = "e" + idx;
      const attr = (n) => (el.getAttribute && el.getAttribute(n)) || "";
      const role = attr("role") || (tag === "a" ? "link" : tag === "input" ? (type || "text") : /^(div|span|li|td|tr|img|i|svg|p|b)$/.test(tag) ? "button" : tag);
      if (isPw(el)) {
        line = "[ref=" + ref + "] password \"•••\"" + (el.value ? " [dolu]" : "");
      } else {
        let lbl = labelOf(el);
        let extra = el.disabled || attr("aria-disabled") === "true" ? " [disabled]" : "";
        if (tag === "select") {
          // Sarmalayan etiketin yazısına seçenekler de girer: ad kendi başına ayıklanır.
          if (el.closest("label") && !attr("aria-label")) lbl = clean(Array.from(el.closest("label").childNodes).filter((n) => !(n.contains && n.contains(el))).map((n) => n.textContent).join(" ")) || clean(el.name);
          const opts = Array.from(el.options || []);
          extra += " [seçili: " + clean((opts[el.selectedIndex] || {}).text) + "] [seçenekler: "
            + opts.slice(0, 15).map((o) => clean(o.text).slice(0, 40)).join(" | ") + (opts.length > 15 ? " | …" : "") + "]";
        } else if (role === "combobox" && tag !== "input") {
          // Sitenin kendi açılır listesi: seçili olan yazısındadır, aria-label'ı olan listede görünmezdi.
          const now = clean(el.innerText).slice(0, 60);
          if (now && now !== lbl) extra += " [seçili: " + now + "]";
        } else if (type === "checkbox" || type === "radio" || attr("aria-checked")) {
          extra += el.checked || attr("aria-checked") === "true" ? " [işaretli]" : " [işaretsiz]";
        }
        if (attr("aria-expanded")) extra += attr("aria-expanded") === "true" ? " [açık]" : " [kapalı]";
        if (attr("aria-selected") === "true" || attr("aria-current") === "page") extra += " [seçili]";
        if (tag === "a" && el.href) {
          try {
            const u = new URL(el.href);
            if (u.protocol === "http:" || u.protocol === "https:") extra += " -> " + u.origin + u.pathname;
          } catch (_) {}
        }
        line = "[ref=" + ref + "] " + role + " \"" + lbl + "\"" + extra;
      }
      lines.push(line);
      used += line.length;
    }
    if (left) lines.push("(" + left + " öğe daha var: kaydırıp yeniden özetle)");
    window.__masaRefs = refs;
    const mainEl = document.querySelector("main,[role='main']");
    const area = mainEl && (mainEl.innerText || "").trim().length > 200 ? mainEl : document.body;
    const body = [area, ...docs.slice(1).map((d) => d.body), ...roots.slice(0, 200).flatMap((r) => Array.from(r.children).filter((x) => !/^(style|script|link|template)$/i.test(x.tagName)))].map((x) => String((x && x.innerText) || "")).filter((x) => x.trim()).join("\n\n").replace(/[^\S\n]+/g, " ").replace(/ ?\n ?/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
    if (body) {
      const room = Math.max(2000, 12000 - lines.join("\n").length);
      let from = 0;
      if (body.length > room && root.scrollTop > tall / 2) {
        from = Math.min(body.length - room, Math.floor(body.length * (root.scrollTop / Math.max(1, root.scrollHeight))));
      }
      lines.push("--- sayfa metni" + (body.length > room ? " (" + (from + 1) + "-" + (from + room) + " / " + body.length + " harf; gerisi için kaydırıp yeniden özetle)" : ""));
      lines.push(body.slice(from, from + room));
    }
    return lines.join("\n").slice(0, 12288);
  } catch (_) { return ""; }
})()"##;

/// v0.3 (6): Ajan tarayıcı eylem betiği (tıkla / yaz / kaydır). Şifre alanı önce "pw:site:hedef" döner; arayüz yeri denetleyip "~" ile yineler.
pub(crate) fn build_agent_act_js(action: &str, ref_id: &str, text: &str, delta_y: i32) -> Result<String, String> {
    // "submit" = yaz, sonra Enter.
    // Sondaki "!": kullanıcı sorulan adıma izin verdi. "~": şifrenin gideceği yer denetlendi (yalnız şifre kapısını açar).
    let sure = action.ends_with('!');
    let known = sure || action.ends_with('~');
    let action = action.trim_end_matches(['!', '~']);
    let submit = action == "submit";
    let action = if submit { "type" } else { action };
    let act_j = serde_json::to_string(action).unwrap_or_else(|_| "\"\"".into());
    let text_j = serde_json::to_string(text).unwrap_or_else(|_| "\"\"".into());
    let ref_idx: usize = match action {
        "scroll" | "mark" | "state" | "find" => 0,
        "key" if ref_id.is_empty() => 0,
        "click" | "type" | "key" | "hover" => {
            let num = ref_id.strip_prefix('e').ok_or("geçersiz ref numarası")?;
            let n: usize = num.parse().map_err(|_| "geçersiz ref numarası")?;
            if n == 0 || n > 9999 {
                return Err("geçersiz ref numarası".into());
            }
            n
        }
        _ => return Err("desteklenmeyen ajan eylemi".into()),
    };
    let dy = delta_y.clamp(-10_000, 10_000);
    Ok(format!(
        r#"(() => {{
  try {{
    if (window.top !== window) return "err:subframe";
    const act = {act_j};
    const docs = [document];
    for (let i = 0; i < docs.length && docs.length < 12; i++) {{
      for (const f of docs[i].querySelectorAll("iframe,frame")) {{
        try {{ const d = f.contentDocument; if (d && d.body) docs.push(d); }} catch (_) {{}}
      }}
    }}
    // Odak çerçevenin ya da web bileşeninin içindeyse asıl öğe.
    const focused = () => {{
      let a = document.activeElement;
      for (let i = 0; a && i < 12; i++) {{
        let inner = a.shadowRoot && a.shadowRoot.activeElement;
        if (!inner && /^i?frame$/i.test(a.tagName || "")) {{ try {{ inner = a.contentDocument && a.contentDocument.activeElement; }} catch (_) {{}} }}
        if (!inner) break;
        a = inner;
      }}
      return a;
    }};
    // Pencere önde değilken (kullanıcı terminalde) tarayıcı odak olaylarını yollamaz: odakla açılan liste açılmaz, alandan
    // çıkınca denetlenen form düğmesini etkinleştirmezdi. Olaylar o durumda elle verilir.
    const turnTo = (x, opt) => {{
      if (typeof x.focus !== "function") return;
      const was = focused();
      x.focus(opt);
      if (x.ownerDocument.hasFocus() || focused() !== x || was === x) return;
      const tell = (to, kinds, other) => kinds.forEach((k, i) => to.dispatchEvent(new FocusEvent(k, {{ bubbles: i > 0, composed: true, relatedTarget: other }})));
      if (was && was !== was.ownerDocument.body) tell(was, ["blur", "focusout"], x);
      tell(x, ["focus", "focusin"], was);
    }};
    const inside = (box, x) => {{ for (let n = x; n; n = n.parentNode || n.host) if (n === box) return true; return false; }};
    // Sorulacak üç durum (Cebrail, 30.12.2026): para, kalıcı silme, kart. Şifre sorulmaz (31.12.2026), gideceği yer denetlenir. Yaklaşık tanıma: düğmenin yazısı (yaygın diller),
    // yazısı yoksa simgesinin adı, "Evet/Onayla" gibi genel yazıda açık pencerenin metni.
    const low = (x) => String(x || "").replace(/[İIı]/g, "i").toLowerCase().replace(/\s+/g, " ").trim();
    const attrOf = (x, n) => (x.getAttribute && x.getAttribute(n)) || "";
    const nameOf = (x) => low([x.innerText || x.value && /^(submit|button|reset)$/i.test(x.type || "") && x.value, attrOf(x, "aria-label"), attrOf(x, "title")].filter(Boolean).join(" ")).slice(0, 160);
    const hintOf = (x) => low([x, ...(x.querySelectorAll ? x.querySelectorAll("img,svg,use,i,span,title") : [])].map((y) => [attrOf(y, "class"), attrOf(y, "alt"), attrOf(y, "href"), attrOf(y, "data-testid"), attrOf(y, "data-icon"), attrOf(y, "title"), attrOf(y, "aria-label"), y.id, y.tagName === "title" ? y.textContent : ""].join(" ")).join(" ")).slice(0, 600);
    const labelOf = (x) => {{
      const cell = x.closest && x.closest("td,th,dd"), left = cell && cell.previousElementSibling;
      const lb = x.labels && x.labels[0] ? x.labels[0].innerText : left ? String(left.textContent || "").slice(0, 80) : "";
      return low([x.name, x.id, x.placeholder, attrOf(x, "aria-label"), lb].join(" "));
    }};
    // Kredi kartı kutusu: formunu gönderen düğme hangi dilde ne derse desin ödemedir ("Weiter", "Suivant").
    const cardField = (x) => /\bcc-/.test(low(attrOf(x, "autocomplete"))) || /kartennummer|num[ée]ro de (la )?carte|n[úu]mero (de|da|do) (la )?(tarjeta|cart[ãa]o)|numero (della )?carta|номер карты|カード番号|卡号|رقم البطاقة|카드 ?번호|kredi kart|card ?number|credit ?card|\bcvv|\bcvc/.test(labelOf(x));
    const passField = (x) => low(x.type) === "password" || low(attrOf(x, "autocomplete")).includes("password") || !!x.__masaPw;
    // Alan adının kayıtlı kısmı: "giris.okul.edu.tr" ve "okul.edu.tr" aynı sitedir.
    // Herkese açık barındırmada (biri.github.io) her alt alan adı ayrı sitedir.
    const siteOf = (h) => {{ const p = h.split("."); return p.slice(p.length > 2 && (p[p.length - 1].length === 2 && p[p.length - 2].length <= 3 || /(^|\.)(github\.io|gitlab\.io|vercel\.app|netlify\.app|pages\.dev|workers\.dev|web\.app|firebaseapp\.com|herokuapp\.com|onrender\.com|blogspot\.com|azurewebsites\.net|cloudfront\.net|amazonaws\.com|glitch\.me|surge\.sh|fly\.dev|ngrok\.io|ngrok-free\.app|trycloudflare\.com|wixsite\.com|weebly\.com|000webhostapp\.com)$/.test(h)) ? -3 : -2).join("."); }};
    // Şifre nereye gidecek: şifresiz bağlantıya yazılmaz; form başka siteye gönderiyorsa söylenir.
    const passTo = (x) => {{
      const at = x.ownerDocument.defaultView.location, own = /^(localhost|127(\.\d+){{3}}|\[::1\])$/;
      const safe = (u) => u.protocol === "https:" || own.test(u.hostname);
      let to = at;
      // Gönderme düğmesinin kendi adresi (formaction) formunkinin yerine geçer.
      const by = x.form && Array.from(x.form.elements).find((y) => /^(submit|image)$/i.test(y.type || "") && y.getAttribute("formaction"));
      const target = by ? by.getAttribute("formaction") : x.form && x.form.getAttribute("action");
      try {{ if (target) to = new URL(target, x.ownerDocument.baseURI); }} catch (_) {{}}
      if (!safe(at) || /^https?:$/.test(to.protocol) && !safe(to)) return "err:insecure_password";
      const there = /^https?:$/.test(to.protocol) && siteOf(to.hostname) !== siteOf(at.hostname) ? to.hostname : "";
      return "pw:" + siteOf(location.hostname) + ":" + there;
    }};
    const cardLike = (x) => cardField(x)
      || /kart (no|numaras)|card ?no\b|\biban\b/.test(labelOf(x))
      // "Güvenlik kodu" kart formunda CVV'dir; giriş ekranında telefona gelen koddur, sorulmaz.
      || /güvenlik kodu|security code/.test(labelOf(x)) && Array.from((x.form || x.ownerDocument).querySelectorAll("input")).some((y) => y !== x && (cardField(y) || /kart (no|numaras)/.test(labelOf(y))));
    const riskWord = (w) => /satin al(?![a-zçğiöşü])|sipariş(i|ini)? (ver|onayl|tamaml)|ödemeyi|öde(me)? yap|^öde\b|şimdi öde|hemen al(?![a-zçğiöşü])|abone(liği)? (ol|başlat)|bağiş yap|\bbuy\b|place (your )?order|\bpay\b|\bpurchase\b(?! (history|orders?\b))|complete order|confirm order|subscribe (now|for)|start (membership|subscription)|donate|checkout now|kaufen|bezahlen|kostenpflichtig|acheter|\bpayer\b|passer (la )?commande|\bcomprar\b|\bpagar\b|realizar pedido|finalizar compra|acquista|\bpaga\b|betalen|\bkopen\b|купить|оплатить|оформить заказ|شراء|ادفع|الدفع|購入|注文を確定|支払|购买|付款|支付|提交订单|구매|결제/.test(w) ? "pay"
      : /(^|[^a-zçğiöşü])sil(iniz|in|me)?($|[^a-zçğiöşü])|kalici olarak|hesabi(mi|ni)? (kapat|sil)|çöpü boşalt|\bdelete\b|\berase\b|permanently|empty (trash|bin)|close (my )?account|\bdestroy\b|silinecek|silinsin|silmek (istedi|üzere)|löschen|supprimer|\beliminar\b|\bborrar\b|\belimina\b|\bexcluir\b|\bapagar\b|verwijderen|удалить|حذف|削除|删除|刪除|삭제/.test(w) ? "delete" : "";
    const ask = (why, x) => "ask:" + why + ":" + String((/^(input|textarea|select)$/i.test(x.tagName) ? "" : x.innerText) || attrOf(x, "aria-label") || (x.labels && x.labels[0] && x.labels[0].innerText) || (/^(submit|button)$/i.test(x.type || "") && x.value) || x.name || "").replace(/\s+/g, " ").trim().slice(0, 60);
    const riskOf = (x, enter) => {{
      const hit = x.closest ? x.closest("button,a,[role='button'],[role='menuitem'],input,summary") || x : x;
      const f = hit.form || (hit.closest && hit.closest("form"));
      const sends = enter ? /^input$/i.test(hit.tagName) : /^(submit|image)$/i.test(hit.type || "");
      const typing = enter && /^(input|textarea|select)$/i.test(hit.tagName);
      const said = typing ? "" : nameOf(hit);
      let own = riskWord(said);
      if (!own && !typing && !said) {{
        const hint = hintOf(hit);
        own = /trash|delete|\bsil\b|remove-?(account|user)|(^|[^a-z])bin([^a-z]|$)/.test(hint) ? "delete" : /(^|[^a-z])(pay|payment|buy|purchase|place-?order|satin-?al|odeme)([^a-z]|$)/.test(hint) ? "pay" : "";
      }}
      if (!own && !typing && /^(evet|tamam|onayl?a|devam|kabul|eminim|bitir|tamamla|ok|okay|yes|confirm|continue|proceed|finish|complete|submit|ja|oui|s[ií]|да|确定|確認|はい|확인|نعم)([^a-zçğiöşü]|$)/.test(said)) {{
        const box = hit.closest && hit.closest("dialog[open],[role='dialog'],[role='alertdialog'],[aria-modal='true'],.modal");
        own = box ? riskWord(low(box.innerText || box.textContent).slice(0, 600)) : "";
        if (!own && /^(onayl?a|bitir|tamamla|confirm|finish|complete)/.test(said) && /checkout|payment|odeme|satinal|siparis-?(onay|ozet)/.test(low((hit.ownerDocument.location || location).pathname))) own = "pay";
      }}
      if (own || !f || !sends) return own;
      if (Array.from(f.elements).some(cardField)) return "pay";
      const b = Array.from(f.elements).find((y) => /^submit$/i.test(y.type || ""));
      return enter && b ? riskWord(nameOf(b)) : "";
    }};
    // Tıklamayla açılan tarayıcı kutusu (alert/confirm/prompt) sayfayı ve ajanı dondurur, kullanıcının da önüne çıkardı. Ajanın tıklaması
    // sürerken kutular burada yanıtlanır: ödeme ya da silme soruyorsa önce kullanıcıya sorulur, değilse onaylanır; metin özete yazılır.
    const talk = (fn) => {{
      const views = docs.map((d) => d.defaultView);
      const old = views.map((w) => [w.alert, w.confirm, w.prompt]);
      const said = [];
      let why = "", what = "";
      const hear = (m) => {{ const t = String(m ?? "").replace(/\s+/g, " ").trim(); if (t) said.push(t.slice(0, 200)); return t; }};
      for (const w of views) {{
        w.alert = (m) => {{ hear(m); }};
        w.confirm = (m) => {{
          const t = hear(m), risk = {sure} ? "" : riskWord(low(t));
          if (!risk) return true;
          why = risk;
          what = t.slice(0, 60);
          return false;
        }};
        w.prompt = (m) => {{ hear(m); return null; }};
      }}
      try {{ fn(); }} finally {{ views.forEach((w, i) => {{ [w.alert, w.confirm, w.prompt] = old[i]; }}); }}
      if (said.length) window.__masaSaid = said.slice(0, 5);
      return why ? "ask:" + why + ":" + what : said.length ? ":said" : "";
    }};
    if (act === "scroll") {{
      // Asıl kayan alan sayfanın içindeki bir kutu olabilir (uygulama düzeni): belge kaymıyorsa o kaydırılır.
      const scroller = (d) => {{
        const w = d.defaultView, doc = d.scrollingElement || d.documentElement;
        if (doc.scrollHeight > w.innerHeight + 40 || !d.elementFromPoint) return doc;
        for (let e = d.elementFromPoint(w.innerWidth / 2, w.innerHeight / 2); e && e !== d.body; e = e.parentElement) {{
          const inner = docs.find((x) => x !== d && x.defaultView.frameElement === e);
          if (inner) return scroller(inner);
          if (e.scrollHeight > e.clientHeight + 40 && /auto|scroll/.test(getComputedStyle(e).overflowY)) return e;
        }}
        return doc;
      }};
      const box = scroller(document);
      const before = box.scrollTop;
      box.scrollBy({{ top: {dy}, behavior: "instant" }});
      return box.scrollTop === before ? "ok:scroll_end" : "ok:scrolled";
    }}
    const now = Date.now();
    const watch = () => {{
      if (!window.__masaMut) {{
        window.__masaMut = {{ t: now, nav: 0 }};
      }}
      const m = window.__masaMut;
      for (const d of docs) {{
        if (d.__masaSeen) continue;
        d.__masaSeen = 1;
        new MutationObserver(() => {{ m.t = Date.now(); }}).observe(d, {{ subtree: true, childList: true, attributes: true, characterData: true }});
        if (d === document) continue;
        // Çerçevede gezinme üst sayfaya bildirilmez: başladığı an yazılır, yeni belge okununca biter. En çok 5 sn beklenir;
        // hiç bitmeyen bir çerçeve her adımı yavaşlatmasın.
        m.t = now;
        m.nav = d.readyState === "loading" ? now : 0;
        d.addEventListener("DOMContentLoaded", () => {{ m.t = Date.now(); m.nav = 0; }});
        d.defaultView.addEventListener("beforeunload", () => {{ m.nav = Date.now(); }});
      }}
    }};
    // Tıklamanın başlattığı istekler (fetch, XHR) sayılır: yanıt gelip ekrana çizilmeden sayfa "durgun" sayılmaz, ajan yarım
    // sayfa okuyup bir tur daha harcamaz. Sayaç yalnız adım sürerken takılıdır, içerik ya da adres okunmaz.
    const net = () => {{
      const m = window.__masaMut;
      if (m.off) m.off();
      m.open = 0;
      m.netAt = now;
      const undo = [];
      for (const d of docs) {{
        const w = d.defaultView, was = w.fetch, X = w.XMLHttpRequest && w.XMLHttpRequest.prototype, send = X && X.send;
        const done = () => {{ m.open = Math.max(0, m.open - 1); m.t = Date.now(); }};
        if (typeof was === "function") {{
          const mine = function (...a) {{ m.open++; const p = was.apply(this, a); p.then(done, done); return p; }};
          w.fetch = mine;
          undo.push(() => {{ if (w.fetch === mine) w.fetch = was; }});
        }}
        if (send) {{
          const mine = function (...a) {{ m.open++; this.addEventListener("loadend", done, {{ once: true }}); return send.apply(this, a); }};
          X.send = mine;
          undo.push(() => {{ if (X.send === mine) X.send = send; }});
        }}
      }}
      m.off = () => {{ undo.forEach((f) => f()); m.off = null; }};
    }};
    if (act === "mark") {{ window.__masaMark = 1; watch(); window.__masaMut.t = now; return "ok:marked"; }}
    if (act === "state") {{
      // Sayfa durumu: işaret duruyorsa aynı belge; "quiet" = belge okunabilir ve 100 ms'dir değişmiyor.
      watch();
      const m = window.__masaMut;
      const early = document.readyState === "loading" || location.href === "about:blank" || now - (m.nav || 0) < 5000;
      const quiet = !early && now - m.t >= 80;
      const asking = m.open > 0 && now - m.netAt < 2500;
      if (quiet && !asking && m.off) m.off();
      return (window.__masaMark ? "ok:same:" : "ok:new:") + (early ? "loading" : asking ? "net" : m.goes && m.t <= m.goes && now - m.goes < 250 ? "wait" : quiet ? "quiet" : "busy");
    }}
    if (act === "find") return docs.map((d) => (d.body && d.body.innerText) || "").join("\n").toLowerCase().includes({text_j}.toLowerCase()) ? "ok:found" : "ok:missing";
    const editable = (x) => !!x && (x.isContentEditable || /^(input|textarea)$/i.test(x.tagName || ""));
    const typing = editable(focused()) && document.hasFocus() && now - ((window.__masaUser || {{}}).t || 0) < 3000;
    if (act === "key" && !{ref_idx}) {{
      if (typing) return "err:user_busy";
      const at = focused();
      if ({text_j} === "Enter" && !{sure} && at) {{ const why = riskOf(at, true); if (why) return ask(why, at); }}
      if (window.__masaUser) window.__masaUser.agent = now + 400;
      window.__masaMark = 1; watch(); window.__masaMut.t = now; net();
      return "ok:key";
    }}
    const refs = window.__masaRefs;
    if (!Array.isArray(refs)) return "err:no_snapshot";
    const el = refs[{ref_idx} - 1];
    if (!el || !el.isConnected || !docs.includes(el.ownerDocument)) return "err:ref_not_found";
    const drawn = (x) => {{
      const st = getComputedStyle(x), b = x.getBoundingClientRect();
      return !!st && st.display !== "none" && st.visibility !== "hidden" && parseFloat(st.opacity) !== 0 && b.width >= 2 && b.height >= 2;
    }};
    // Kutusu gizli, etiketi görünen seçim (özette de böyle listelenir): tıklama etikete yapılır.
    const face = drawn(el) ? el : /^(checkbox|radio)$/i.test(el.type || "") ? Array.from(el.labels || []).find(drawn) : null;
    if (!face) return "err:hidden";
    const r = face.getBoundingClientRect();
    const cur = focused();
    const home = el.ownerDocument.defaultView;
    if (el.disabled || (el.getAttribute && el.getAttribute("aria-disabled") === "true")) return "err:disabled";
    if (typing && cur !== el) return "err:user_busy";
    if (act === "key") {{
      if ({text_j} === "Enter" && !{sure}) {{ const why = riskOf(el, true); if (why) return ask(why, el); }}
      turnTo(el);
      if (window.__masaUser) window.__masaUser.agent = now + 400;
      window.__masaMark = 1; watch(); window.__masaMut.t = now; net();
      return "ok:key";
    }}
    if (act === "click" || act === "hover") {{
      if (act === "click" && !{sure}) {{ const why = riskOf(el, false); if (why) return ask(why, el); }}
      if (home !== window) face.scrollIntoView({{ block: "nearest", inline: "nearest", behavior: "instant" }});
      else if (r.top < 0 || r.bottom > innerHeight) face.scrollIntoView({{ block: "center", inline: "nearest", behavior: "instant" }});
      if (act === "click") turnTo(el, {{ preventScroll: true }});
      const at = face.getBoundingClientRect();
      // Üstünü başka bir şey (çerez kutusu, pencere) örtüyorsa kullanıcı da tıklayamazdı: ajan önce onu kapatmalı.
      let px = at.x + at.width / 2, py = at.y + at.height / 2;
      const top = home.document.elementFromPoint && home.document.elementFromPoint(px, py);
      if (top && !inside(face, top) && !inside(top, face) && !(el.labels && Array.from(el.labels).some((l) => l.contains(top)))) return "err:covered";
      for (let w = home; w !== window && w.frameElement; w = w.parent) {{
        const f = w.frameElement, fr = f.getBoundingClientRect();
        px += fr.x + f.clientLeft;
        py += fr.y + f.clientTop;
        const over = f.ownerDocument.elementFromPoint && f.ownerDocument.elementFromPoint(px, py);
        if (over && !inside(over, f)) return "err:covered";
      }}
      window.__masaMark = 1; watch(); window.__masaMut.t = now; net();
      // Bağlantı ve gönderme düğmesi sayfa açabilir: gezinme bildirilene ya da sayfa değişene dek kısa süre beklenir.
      const link = el.closest && el.closest("a[href]");
      window.__masaMut.goes = act === "click" && (link && !/^\s*(#|javascript:)/i.test(link.getAttribute("href")) || /^(submit|image)$/i.test(el.type || "") && el.form) ? now : 0;
      if (act === "hover") {{
        // Betik olayları arkadaki sekmede de çalışır; yalnız :hover ile açılan menü için gerçek fare hareketini kabuk yollar.
        const spot = {{ cancelable: true, composed: true, clientX: at.x + at.width / 2, clientY: at.y + at.height / 2 }};
        for (const [kind, make] of [["pointer", PointerEvent], ["mouse", MouseEvent]]) {{
          el.dispatchEvent(new make(kind + "over", {{ ...spot, bubbles: true }}));
          for (let n = el; n && n.dispatchEvent && n !== n.ownerDocument; n = n.parentElement) n.dispatchEvent(new make(kind + "enter", spot));
          el.dispatchEvent(new make(kind + "move", {{ ...spot, bubbles: true }}));
        }}
        return "ok:hover:" + Math.round(px) + "," + Math.round(py);
      }}
      const init = {{ bubbles: true, cancelable: true, composed: true, button: 0, clientX: at.x + at.width / 2, clientY: at.y + at.height / 2 }};
      face.dispatchEvent(new PointerEvent("pointerdown", {{ ...init, pointerType: "mouse", isPrimary: true, buttons: 1 }}));
      face.dispatchEvent(new MouseEvent("mousedown", {{ ...init, buttons: 1 }}));
      face.dispatchEvent(new PointerEvent("pointerup", {{ ...init, pointerType: "mouse", isPrimary: true }}));
      face.dispatchEvent(new MouseEvent("mouseup", init));
      const heard = talk(() => face.click());
      return heard.startsWith("ask:") ? heard : "ok:clicked" + heard;
    }}
    if (act === "type") {{
      const t = (el.type || "").toLowerCase();
      if (!{sure} && cardLike(el)) return ask("secret", el);
      if (passField(el)) {{
        if (!{known}) return passTo(el);
        el.__masaPw = 1;
      }}
      if (!{sure} && {submit}) {{ const why = riskOf(el, true); if (why) return ask(why, el); }}
      const tag = (el.tagName || "").toLowerCase();
      // Tarih, saat ve sayı kutusu yalnız kendi biçimini alır; başka yazım sessizce boş kalırdı.
      const val = (() => {{
        const v = {text_j}, d = /^\s*(\d{{1,2}})[./-](\d{{1,2}})[./-](\d{{4}})(?:[ T]+(\d{{1,2}})[:.](\d{{2}}))?\s*$/.exec(v), two = (x) => x.padStart(2, "0");
        if (tag !== "input") return v;
        if (d && t === "date") return d[3] + "-" + two(d[2]) + "-" + two(d[1]);
        if (d && t === "datetime-local") return d[3] + "-" + two(d[2]) + "-" + two(d[1]) + "T" + two(d[4] || "0") + ":" + (d[5] || "00");
        if (t === "time") return v.trim().replace(/^(\d{{1,2}})[:.](\d{{2}})$/, (_, h, m) => two(h) + ":" + m);
        return t === "number" && /^\s*-?\d+,\d+\s*$/.test(v) ? v.trim().replace(",", ".") : v;
      }})();
      if (el.readOnly) return "err:disabled";
      if (tag === "input" && ["checkbox", "radio", "button", "submit", "reset", "image", "file", "hidden"].includes(t)) return "err:not_editable";
      el.scrollIntoView({{ block: "center", inline: "nearest" }});
      turnTo(el, {{ preventScroll: true }});
      const fire = (n) => el.dispatchEvent(new Event(n, {{ bubbles: true }}));
      if (tag === "select") {{
        // Türkçe harf: "İzmir".toLowerCase() "izmir" değildir (noktayı ayrı karakter bırakır).
        const fold = (x) => x.trim().replace(/[İIı]/g, "i").toLowerCase();
        const want = fold(val);
        const opts = Array.from(el.options);
        const hit = opts.find((o) => fold(o.text) === want || fold(o.value) === want)
          || (want && opts.find((o) => fold(o.text).includes(want)));
        if (!hit || hit.disabled) return "err:no_option";
        el.selectedIndex = hit.index;
        fire("input");
        fire("change");
        return "ok:selected";
      }}
      if (tag === "input" || tag === "textarea") {{
        const proto = tag === "textarea" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        const desc = Object.getOwnPropertyDescriptor(proto, "value");
        // Eski siteler listeyi tuş olayıyla süzer (keyup): son harfin olayları da verilir.
        const put = (x, v) => {{
          const k = {{ key: v.slice(-1) || "Backspace", bubbles: true, cancelable: true, composed: true }};
          x.dispatchEvent(new KeyboardEvent("keydown", k));
          if (desc && desc.set) desc.set.call(x, v);
          else x.value = v;
          x.dispatchEvent(new Event("input", {{ bubbles: true }}));
          x.dispatchEvent(new KeyboardEvent("keyup", k));
        }};
        // Tek harflik kutulara bölünmüş doğrulama kodu: her harf kendi kutusuna gider.
        const cells = el.maxLength === 1 && val.length > 1 ? Array.from((el.form || el.ownerDocument).querySelectorAll("input")).filter((x) => x.maxLength === 1 && !x.disabled && drawn(x)) : [];
        const from = cells.indexOf(el);
        if (from >= 0 && cells.length > 1) {{
          const code = val.replace(/[\s-]/g, "");
          if (code.length > cells.length - from) return "err:bad_value";
          Array.from(code).forEach((c, i) => {{ if (i) turnTo(cells[from + i], {{ preventScroll: true }}); if (cells[from + i].value !== c) put(cells[from + i], c); }});
        }} else {{
          put(el, val);
          if (val && !el.value) return "err:bad_value";
          fire("change");
        }}
      }} else if (el.isContentEditable) {{
        home.getSelection().selectAllChildren(el);
        if (!home.document.execCommand("insertText", false, val)) {{
          el.textContent = val;
          fire("input");
        }}
      }} else return "err:not_editable";
      if (!{submit}) return "ok:typed";
      window.__masaMark = 1; watch(); window.__masaMut.t = now; net();
      const key = {{ key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true, composed: true }};
      const heard = talk(() => {{
        const go = el.dispatchEvent(new KeyboardEvent("keydown", key)) && el.dispatchEvent(new KeyboardEvent("keypress", key));
        el.dispatchEvent(new KeyboardEvent("keyup", key));
        if (go && tag === "input" && el.form) el.form.requestSubmit();
      }});
      return heard.startsWith("ask:") ? heard : "ok:submitted" + heard;
    }}
    return "err:unknown_action";
  }} catch (_) {{ return "err:exception"; }}
}})()"#
    ))
}

/// "ok:hover:x,y" yanıtından fare olayı. Yer sayfanın kendi (CSS) noktasıdır: %125 yakınlaştırmada da çarpılmaz (WebView2'de ölçüldü).
pub(crate) fn hover_event(status: &str) -> Option<String> {
    let (x, y) = status.strip_prefix("ok:hover:")?.split_once(',')?;
    let at = |v: &str| v.parse::<f64>().ok().filter(|v| (0.0..=20_000.0).contains(v));
    Some(serde_json::json!({ "type": "mouseMoved", "x": at(x)?, "y": at(y)?, "button": "none", "pointerType": "mouse" }).to_string())
}

/// Ajanın basabildiği tuşlar: yalnız adı belli gezinme ve düzenleme tuşları (harf yazmak için `type` vardır).
pub(crate) fn key_events(name: &str) -> Result<Vec<String>, String> {
    let (vk, text) = match name {
        "Enter" => (13, "\r"),
        "Tab" => (9, ""),
        "Escape" => (27, ""),
        "Backspace" => (8, ""),
        "Delete" => (46, ""),
        "Space" => (32, " "),
        "ArrowUp" => (38, ""),
        "ArrowDown" => (40, ""),
        "ArrowLeft" => (37, ""),
        "ArrowRight" => (39, ""),
        "PageUp" => (33, ""),
        "PageDown" => (34, ""),
        "Home" => (36, ""),
        "End" => (35, ""),
        _ => return Err("bilinmeyen tuş".into()),
    };
    let key = if name == "Space" { " " } else { name };
    let ev = |kind: &str, text: &str| {
        serde_json::json!({ "type": kind, "key": key, "code": name, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk, "text": text }).to_string()
    };
    Ok(vec![ev(if text.is_empty() { "rawKeyDown" } else { "keyDown" }, text), ev("keyUp", "")])
}

#[tauri::command]
pub(crate) async fn browser_agent_snapshot(
    caller: Webview,
    state: State<'_, Browser>,
    page_id: String,
) -> Result<String, String> {
    ensure_main_webview(caller.label())?;
    check_page_id(&page_id)?;
    let wv = state.non_incognito_webview(&page_id)?;
    let (tx, rx) = std::sync::mpsc::channel();
    wv.eval_with_callback(AGENT_SNAPSHOT_JS, move |json| {
        let _ = tx.send(json);
    })
    .map_err(|e| e.to_string())?;
    let raw = tauri::async_runtime::spawn_blocking(move || rx.recv_timeout(Duration::from_secs(5)))
        .await
        .map_err(|e| e.to_string())?
        .map_err(|_| "sayfa özeti zaman aşımı".to_string())?;
    let text: String = serde_json::from_str(&raw).unwrap_or_default();
    Ok(sanitize_text(&text))
}

#[tauri::command]
pub(crate) async fn browser_agent_act(
    caller: Webview,
    state: State<'_, Browser>,
    page_id: String,
    action: String,
    ref_id: String,
    text: String,
    delta_y: i32,
) -> Result<String, String> {
    ensure_main_webview(caller.label())?;
    check_page_id(&page_id)?;
    let wv = state.non_incognito_webview(&page_id)?;
    let js = build_agent_act_js(&action, &ref_id, &text, delta_y)?;
    let keys = if action.starts_with("key") { key_events(&text)? } else { Vec::new() };
    let (tx, rx) = std::sync::mpsc::channel();
    wv.eval_with_callback(&js, move |json| {
        let _ = tx.send(json);
    })
    .map_err(|e| e.to_string())?;
    let raw = tauri::async_runtime::spawn_blocking(move || rx.recv_timeout(Duration::from_secs(5)))
        .await
        .map_err(|e| e.to_string())?
        .map_err(|_| "tarayıcı eylemi zaman aşımı".to_string())?;
    let status: String = serde_json::from_str(&raw).unwrap_or_default();
    if status == "ok:key" {
        com::press(&wv, keys)?;
    } else if let Some(event) = hover_event(&status) {
        com::hover(&wv, event)?;
        return Ok("ok:hovered".into());
    }
    match status.as_str() {
        s if s.starts_with("ok:") || s.starts_with("ask:") || s.starts_with("pw:") => Ok(status),
        "err:covered" => Err("öğenin üstünü başka bir şey örtüyor (pencere, çerez kutusu); yeniden özetleyip önce onu kapatın".into()),
        "err:no_snapshot" => Err("önce masa_tarayici_ozet ile sayfa özeti alınmalı".into()),
        "err:ref_not_found" => Err("hedef öğe bulunamadı; sayfayı yeniden özetleyin".into()),
        "err:hidden" => Err("hedef öğe görünür değil".into()),
        "err:disabled" => Err("hedef öğe şu an kullanılamıyor (devre dışı ya da salt okunur)".into()),
        "err:no_option" => Err("listede böyle bir seçenek yok; özetteki seçeneklerden birini yazın".into()),
        "err:bad_value" => Err("kutu bu yazımı almadı: tarih 2026-12-31, saat 09:30, sayı 12.5 biçiminde yazın".into()),
        "err:insecure_password" => Err("bu sayfanın bağlantısı şifreli değil (https yok); şifre yazılmadı. Kullanıcıya söyle, isterse kendi yazar".into()),
        "err:user_busy" => Err("kullanıcı şu an bu sayfada yazıyor; birkaç saniye bekleyip yeniden deneyin".into()),
        "err:not_editable" => Err("hedef öğe metin giriş alanı değil".into()),
        _ => Err("tarayıcı eylemi uygulanamadı".into()),
    }
}

#[tauri::command]
pub(crate) async fn browser_agent_screenshot(
    caller: Webview,
    state: State<'_, Browser>,
    page_id: String,
) -> Result<String, String> {
    ensure_main_webview(caller.label())?;
    check_page_id(&page_id)?;
    let wv = state.non_incognito_webview(&page_id)?;
    let pseen = state.password_seen_flag(&page_id)?;
    if pseen.load(Ordering::SeqCst) {
        return Err(SCREENSHOT_FORBIDDEN.into());
    }
    // Canlı DOM denetimi: SPA/modal ile sonradan eklenen veya kasa doldurulmuş şifre alanı ekran görüntüsüne girmesin.
    let (tx, rx) = std::sync::mpsc::channel();
    wv.eval_with_callback(HAS_PASSWORD_JS, move |json| {
        let _ = tx.send(json);
    })
    .map_err(|e| e.to_string())?;
    let json = tauri::async_runtime::spawn_blocking(move || rx.recv_timeout(Duration::from_secs(2)))
        .await
        .map_err(|e| e.to_string())?
        .map_err(|_| "şifre alanı denetlenemedi".to_string())?;
    let live = serde_json::from_str::<bool>(&json).unwrap_or(true);
    if live {
        pseen.store(true, Ordering::SeqCst);
    }
    if screenshot_forbidden(pseen.load(Ordering::SeqCst), live) {
        return Err(SCREENSHOT_FORBIDDEN.into());
    }
    com::capture_screenshot_png(&wv).await
}

#[tauri::command]
pub(crate) async fn browser_close(caller: Webview, state: State<'_, Browser>, page_id: String) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    let tab = state.lock().remove(&page_id);
    match tab {
        Some(t) => t.webview.close().map_err(|e| e.to_string()),
        None => Ok(()),
    }
}

/// Pencere boyutu/DPI değişince: arayüze yeniden ölçme olayı + kayıtlı dikdörtgenleri yeni alana kıstırma.
pub(crate) fn relayout(app: &AppHandle) {
    let _ = app.emit_to("main", EV_RELAYOUT, serde_json::json!({}));
    let Some(state) = app.try_state::<Browser>() else { return };
    let tabs: Vec<_> = state.lock().values().map(|t| (t.webview.clone(), t.rect, t.visible)).collect();
    for (wv, r, v) in tabs {
        apply_layout(app, &wv, r, v);
    }
}

fn close_all(state: &Browser) {
    let tabs: Vec<_> = state.lock().drain().map(|(_, t)| t.webview).collect();
    for wv in tabs {
        let _ = wv.close();
    }
}

/// `RunEvent::ExitRequested` için. true dönerse çıkış ertelenmeli: arayüze 500 ms süre flush'ı verilir,
/// ardından tüm sekmeler kapatılıp `app.exit(code)` yeniden çağrılır (yetim msedgewebview2 bırakılmaz).
pub(crate) fn shutdown_browser(app: &AppHandle, code: Option<i32>) -> bool {
    let Some(state) = app.try_state::<Browser>() else { return false };
    let has_tabs = !state.lock().is_empty();
    let Some(code) = begin_shutdown(has_tabs, &state.closing, code) else {
        close_all(&state);
        return false;
    };
    let _ = app.emit_to("main", EV_SHUTDOWN, serde_json::json!({}));
    let app = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(SHUTDOWN_FLUSH);
        if let Some(state) = app.try_state::<Browser>() {
            close_all(&state);
        }
        app.exit(code);
    });
    true
}

#[cfg(windows)]
mod com {
    //! WebView2 COM kancaları (G3-G7, §2.7). Tümü ana iş parçacığında `with_webview` içinde kurulur.
    use std::cell::{Cell, RefCell};
    use std::collections::VecDeque;
    use std::rc::Rc;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::Arc;
    use std::time::{Duration, Instant};

    use tauri::{AppHandle, Emitter, Manager, Webview};
    use webview2_com::Microsoft::Web::WebView2::Win32::*;
    use webview2_com::{
        take_pwstr, AcceleratorKeyPressedEventHandler, AddScriptToExecuteOnDocumentCreatedCompletedHandler,
        CallDevToolsProtocolMethodCompletedHandler, ContentLoadingEventHandler, DocumentTitleChangedEventHandler,
        DownloadStartingEventHandler, FaviconChangedEventHandler, FocusChangedEventHandler, GetFaviconCompletedHandler,
        HistoryChangedEventHandler, IsDocumentPlayingAudioChangedEventHandler, LaunchingExternalUriSchemeEventHandler,
        NavigationCompletedEventHandler, NavigationStartingEventHandler, NewWindowRequestedEventHandler,
        PermissionRequestedEventHandler,
        ProcessFailedEventHandler, SourceChangedEventHandler, TrySuspendCompletedHandler,
        WebResourceRequestedEventHandler, WindowCloseRequestedEventHandler, ZoomFactorChangedEventHandler,
    };
    use windows::core::{Interface, HSTRING, PWSTR};
    use windows::Win32::System::Com::IStream;
    use windows::Win32::UI::Input::KeyboardAndMouse::{GetKeyState, VK_CONTROL, VK_MENU, VK_SHIFT};

    use super::{
        display_url, emit_blocked, favicon_data_url, guard_js, navigation_error_message, navigation_resets_password_seen,
        new_window_decision, shortcut_key, shortcut_needs_ui_focus, Browser, DetailPayload, StatePayload, EV_CRASHED, EV_DETAIL,
        EV_NEW_TAB, EV_SHORTCUT, EV_STATE, FAVICON_MAX,
    };
    use crate::daemon::log;
    use crate::url::{is_allowed_navigation, is_forbidden_resource};

    type Hooked = std::sync::mpsc::Sender<Result<(), String>>;

    fn with_core(wv: &Webview, f: impl FnOnce(ICoreWebView2) -> windows::core::Result<()> + Send + 'static) -> Result<(), String> {
        wv.with_webview(move |pw| {
            if let Err(e) = unsafe { pw.controller().CoreWebView2() }.and_then(f) {
                log(&format!("tarayıcı COM çağrısı başarısız: {e}"));
            }
        })
        .map_err(|e| e.to_string())
    }

    pub(super) fn history(wv: &Webview, forward: bool) -> Result<(), String> {
        with_core(wv, move |core| unsafe { if forward { core.GoForward() } else { core.GoBack() } })
    }

    pub(super) fn stop(wv: &Webview) -> Result<(), String> {
        with_core(wv, |core| unsafe { core.Stop() })
    }

    pub(super) fn set_muted(wv: &Webview, muted: bool) -> Result<(), String> {
        with_core(wv, move |core| unsafe { core.cast::<ICoreWebView2_8>()?.SetIsMuted(muted) })
    }

    pub(super) fn suspend(wv: &Webview) {
        let _ = with_core(wv, |core| unsafe {
            core.cast::<ICoreWebView2_3>()?.TrySuspend(&TrySuspendCompletedHandler::create(Box::new(|_, _| Ok(()))))
        });
    }

    /// Arkada uyutulan sekme betik çalıştırmaz: ajan ona dokunmadan önce uyandırılır (uyanıksa etkisiz).
    pub(super) fn resume(wv: &Webview) {
        let _ = with_core(wv, |core| unsafe { core.cast::<ICoreWebView2_3>()?.Resume() });
    }

    /// Süreç içi DevTools çağrısı (dış port açılmaz): ajanın adı belli tuşları gerçek tuş olarak basması için.
    pub(super) fn send_key(core: &ICoreWebView2, params: &str) -> windows::core::Result<()> {
        core_call(core, "Input.dispatchKeyEvent", params, std::sync::mpsc::channel().0)
    }

    pub(super) fn press(wv: &Webview, events: Vec<String>) -> Result<(), String> {
        with_core(wv, move |core| events.iter().try_for_each(|e| send_key(&core, e)))
    }

    pub(super) fn hover(wv: &Webview, event: String) -> Result<(), String> {
        with_core(wv, move |core| send_mouse(&core, &event))
    }

    pub(super) fn send_mouse(core: &ICoreWebView2, params: &str) -> windows::core::Result<()> {
        core_call(core, "Input.dispatchMouseEvent", params, std::sync::mpsc::channel().0)
    }

    /// H2: WebView2 COM üzerinden gerçek üst çerçeve URL'sini okur; yükleniyorsa veya https değilse reddeder.
    pub(super) async fn current_https_source(wv: &Webview, loading: &AtomicBool) -> Result<(String, String, String), String> {
        if loading.load(Ordering::SeqCst) {
            return Err("sayfa henüz yükleniyor; yükleme bitince tekrar deneyin".into());
        }
        let (tx, rx) = std::sync::mpsc::channel();
        wv.with_webview(move |pw| {
            let res = unsafe {
                pw.controller().CoreWebView2().and_then(|core| {
                    let mut url = PWSTR::null();
                    core.Source(&mut url)?;
                    Ok(take_pwstr(url))
                })
            };
            let _ = tx.send(res.map_err(|e| e.to_string()));
        })
        .map_err(|e| e.to_string())?;
        let raw = tauri::async_runtime::spawn_blocking(move || rx.recv_timeout(Duration::from_secs(2)))
            .await
            .map_err(|e| e.to_string())?
            .map_err(|_| "sayfa adresi okunamadı".to_string())??;
        if loading.load(Ordering::SeqCst) {
            return Err("sayfa yönleniyor; yükleme bitince tekrar deneyin".into());
        }
        if raw.starts_with("chrome-error:") || raw.starts_with("about:") {
            return Err("sayfa henüz yüklenmedi veya hata sayfasında".into());
        }
        let parsed = crate::url::parse_http_url(&raw)?;
        if parsed.scheme() != "https" {
            return Err("güvensiz bağlantı (http): şifre yalnızca https sayfalarında doldurulur".into());
        }
        let host = parsed.host_str().ok_or("geçersiz alan adı")?.to_string();
        let origin = parsed.origin().ascii_serialization();
        Ok((parsed.to_string(), origin, host))
    }

    /// v0.3 (6): Harici CDP portu AÇMADAN süreç içi WebView2 COM ile PNG ekran görüntüsü (base64) alır.
    pub(super) async fn capture_screenshot_png(wv: &Webview) -> Result<String, String> {
        let b64 = capture(wv, r#"{"format":"png"}"#, Duration::from_secs(5)).await?;
        if !b64.starts_with("iVBORw0KGgo") || b64.len() > 2_800_000 {
            return Err("geçersiz veya aşırı büyük ekran görüntüsü".into());
        }
        Ok(b64)
    }

    /// Menü açılırken sayfanın yerinde duracak JPEG; geç kalırsa işe yaramaz, bu yüzden kısa beklenir.
    pub(super) async fn capture_still_jpeg(wv: &Webview) -> Result<String, String> {
        let b64 = capture(wv, STILL_PARAMS, Duration::from_secs(1)).await?;
        if !b64.starts_with("/9j/") || b64.len() > 4_000_000 {
            return Err("geçersiz veya aşırı büyük sayfa resmi".into());
        }
        Ok(b64)
    }

    /// CDP ile sayfanın resmini ister; ham JSON yanıtı kanala düşer (harici CDP portu açılmaz).
    pub(super) unsafe fn request_capture(
        core: &ICoreWebView2,
        params: &str,
        tx: std::sync::mpsc::Sender<Result<String, String>>,
    ) -> windows::core::Result<()> {
        core_call(core, "Page.captureScreenshot", params, tx)
    }

    fn core_call(
        core: &ICoreWebView2,
        method: &str,
        params: &str,
        tx: std::sync::mpsc::Sender<Result<String, String>>,
    ) -> windows::core::Result<()> {
        unsafe { core.CallDevToolsProtocolMethod(
            &HSTRING::from(method),
            &HSTRING::from(params),
            &CallDevToolsProtocolMethodCompletedHandler::create(Box::new(move |hr, json| {
                let _ = tx.send(hr.map(|()| json).map_err(|e| e.to_string()));
                Ok(())
            })),
        ) }
    }

    pub(super) const STILL_PARAMS: &str = r#"{"format":"jpeg","quality":72,"optimizeForSpeed":true}"#;

    pub(super) fn capture_data(raw_json: &str) -> Result<String, String> {
        let val: serde_json::Value = serde_json::from_str(raw_json).map_err(|_| "ekran görüntüsü çözülemedi")?;
        Ok(val.get("data").and_then(|v| v.as_str()).ok_or("ekran görüntüsü verisi boş")?.to_string())
    }

    async fn capture(wv: &Webview, params: &'static str, wait: Duration) -> Result<String, String> {
        let (tx, rx) = std::sync::mpsc::channel::<Result<String, String>>();
        wv.with_webview(move |pw| {
            if let Err(e) = unsafe { pw.controller().CoreWebView2().and_then(|core| request_capture(&core, params, tx.clone())) } {
                let _ = tx.send(Err(e.to_string()));
            }
        })
        .map_err(|e| e.to_string())?;
        let raw_json = tauri::async_runtime::spawn_blocking(move || rx.recv_timeout(wait))
            .await
            .map_err(|e| e.to_string())?
            .map_err(|_| "ekran görüntüsü zaman aşımı".to_string())??;
        capture_data(&raw_json)
    }

    /// Sonuç `done` kanalına yazılır: Ok yalnız tüm kancalar ve koruma betiği kayda girdikten sonra.
    pub(super) fn install_hooks(
        wv: &Webview,
        app: AppHandle,
        page_id: String,
        local: bool,
        loading: Arc<AtomicBool>,
        password_seen: Arc<AtomicBool>,
        done: Hooked,
    ) {
        let fail = done.clone();
        let res = wv.with_webview(move |pw| {
            if let Err(e) = unsafe {
                hooks(pw.controller(), pw.environment(), app, page_id, local, (loading, password_seen), done)
            } {
                let _ = fail.send(Err(e.to_string()));
            }
        });
        if let Err(e) = res {
            log(&format!("tarayıcı kancaları kurulamadı: {e}"));
        }
    }

    /// Gezinme durumu: yükleniyor, son hata (yeni gezinmede sıfırlanır) ve son hedef adres.
    #[derive(Default)]
    struct Nav {
        loading: Cell<bool>,
        error: RefCell<Option<String>>,
        target: RefCell<String>,
        /// B2-R2: en son gerçek belge commit'inin adresi (password_seen sıfırlama kıyası).
        committed: RefCell<String>,
    }

    unsafe fn state(core: &ICoreWebView2, page_id: &str, nav: &Nav) -> StatePayload {
        let mut url = PWSTR::null();
        let mut title = PWSTR::null();
        let (mut back, mut fwd) = (Default::default(), Default::default());
        let _ = core.Source(&mut url);
        let _ = core.DocumentTitle(&mut title);
        let _ = core.CanGoBack(&mut back);
        let _ = core.CanGoForward(&mut fwd);
        StatePayload {
            page_id: page_id.to_string(),
            url: display_url(&take_pwstr(url), &nav.target.borrow()),
            title: take_pwstr(title).chars().take(300).collect(),
            loading: nav.loading.get(),
            can_go_back: back.as_bool(),
            can_go_forward: fwd.as_bool(),
            error: nav.error.borrow().clone(),
        }
    }

    /// Akışı en çok FAVICON_MAX + 1 bayt okur (fazlası `favicon_data_url`de reddedilir).
    unsafe fn read_stream(stream: &IStream) -> Vec<u8> {
        let mut out = Vec::new();
        let mut buf = [0u8; 8192];
        while out.len() <= FAVICON_MAX {
            let mut n = 0u32;
            if stream.Read(buf.as_mut_ptr().cast(), buf.len() as u32, Some(&mut n)).is_err() || n == 0 {
                break;
            }
            out.extend_from_slice(&buf[..n as usize]);
        }
        out
    }

    /// İkincil durum olayları (`masa://browser-detail`): klavye odağı, yakınlaştırma, ses, site simgesi.
    pub(super) unsafe fn detail_hooks(
        controller: &ICoreWebView2Controller,
        core: &ICoreWebView2,
        emit: Rc<dyn Fn(DetailPayload)>,
    ) -> windows::core::Result<()> {
        let mut token = Default::default();
        // Sayfa klavye odağını aldı: arayüz bölmeyi de odaklı sayar.
        let e = emit.clone();
        controller.add_GotFocus(
            &FocusChangedEventHandler::create(Box::new(move |_, _| {
                e(DetailPayload { focused: Some(true), ..Default::default() });
                Ok(())
            })),
            &mut token,
        )?;
        let e = emit.clone();
        controller.add_ZoomFactorChanged(
            &ZoomFactorChangedEventHandler::create(Box::new(move |c, _| {
                if let Some(c) = c {
                    let mut zoom = 1.0f64;
                    c.ZoomFactor(&mut zoom)?;
                    e(DetailPayload { zoom: Some(zoom), ..Default::default() });
                }
                Ok(())
            })),
            &mut token,
        )?;
        // Ses ve site simgesi süs sayılır: eski WebView2'de arabirim yoksa sekme yine açılır.
        if let Ok(core8) = core.cast::<ICoreWebView2_8>() {
            let e = emit.clone();
            core8.add_IsDocumentPlayingAudioChanged(
                &IsDocumentPlayingAudioChangedEventHandler::create(Box::new(move |wv, _| {
                    if let Some(c) = wv.and_then(|w| w.cast::<ICoreWebView2_8>().ok()) {
                        let mut on = Default::default();
                        c.IsDocumentPlayingAudio(&mut on)?;
                        e(DetailPayload { audible: Some(on.as_bool()), ..Default::default() });
                    }
                    Ok(())
                })),
                &mut token,
            )?;
        }
        if let Ok(core15) = core.cast::<ICoreWebView2_15>() {
            core15.add_FaviconChanged(
                &FaviconChangedEventHandler::create(Box::new(move |wv, _| {
                    let Some(c) = wv.and_then(|w| w.cast::<ICoreWebView2_15>().ok()) else { return Ok(()) };
                    let e = emit.clone();
                    c.GetFavicon(
                        COREWEBVIEW2_FAVICON_IMAGE_FORMAT_PNG,
                        &GetFaviconCompletedHandler::create(Box::new(move |res, stream| {
                            let icon = res.ok().and(stream).and_then(|s| favicon_data_url(&read_stream(&s))).unwrap_or_default();
                            e(DetailPayload { favicon: Some(icon), ..Default::default() });
                            Ok(())
                        })),
                    )
                })),
                &mut token,
            )?;
        }
        Ok(())
    }

    unsafe fn hooks(
        controller: ICoreWebView2Controller,
        env: ICoreWebView2Environment,
        app: AppHandle,
        pid: String,
        local: bool,
        (loading_flag, password_seen): (Arc<AtomicBool>, Arc<AtomicBool>),
        done: Hooked,
    ) -> windows::core::Result<()> {
        let core = controller.CoreWebView2()?;
        let mut token = Default::default();
        // Çocuğa IPC/köprü yok (G2 savunma derinliği), parola/otomatik doldurma kapalı.
        let settings = core.Settings()?;
        settings.SetIsWebMessageEnabled(false)?;
        settings.SetAreHostObjectsAllowed(false)?;
        if let Ok(s4) = settings.cast::<ICoreWebView2Settings4>() {
            s4.SetIsPasswordAutosaveEnabled(false)?;
            s4.SetIsGeneralAutofillEnabled(false)?;
        }
        // Ctrl + tekerlek ve Ctrl +/-/0 ile yakınlaştırma (wry varsayılanı kapalıdır).
        settings.SetIsZoomControlEnabled(true)?;

        let (a, p) = (app.clone(), pid.clone());
        controller.add_AcceleratorKeyPressed(
            &AcceleratorKeyPressedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut kind = COREWEBVIEW2_KEY_EVENT_KIND::default();
                args.KeyEventKind(&mut kind)?;
                if kind != COREWEBVIEW2_KEY_EVENT_KIND_KEY_DOWN && kind != COREWEBVIEW2_KEY_EVENT_KIND_SYSTEM_KEY_DOWN {
                    return Ok(());
                }
                let mut vk = 0u32;
                args.VirtualKey(&mut vk)?;
                let down = |k: windows::Win32::UI::Input::KeyboardAndMouse::VIRTUAL_KEY| GetKeyState(k.0 as i32) < 0;
                if let Some(key) = shortcut_key(vk, down(VK_CONTROL), down(VK_SHIFT), down(VK_MENU)) {
                    args.SetHandled(true)?;
                    let mut status = COREWEBVIEW2_PHYSICAL_KEY_STATUS::default();
                    args.PhysicalKeyStatus(&mut status)?;
                    if !status.WasKeyDown.as_bool() {
                        if shortcut_needs_ui_focus(key) {
                            if let Some(main) = a.get_webview("main") {
                                // Olay işleyicisinin içinde MoveFocus çağrılmaz: ana döngüye bırakılır.
                                tauri::async_runtime::spawn(async move { let _ = main.set_focus(); });
                            }
                        }
                        let _ = a.emit_to("main", EV_SHORTCUT, serde_json::json!({ "pageId": p, "key": key }));
                    }
                }
                Ok(())
            })),
            &mut token,
        )?;

        let (a, p) = (app.clone(), pid.clone());
        detail_hooks(&controller, &core, Rc::new(move |d: DetailPayload| {
            let _ = a.emit_to("main", EV_DETAIL, DetailPayload { page_id: p.clone(), ..d });
        }))?;

        // ORTA-1: hata durumu tek yerde tutulur; başlık/geçmiş olayları onu ezmez, yeni gezinme sıfırlar.
        let nav = Rc::new(Nav::default());
        let (a, p, n, lf) = (app.clone(), pid.clone(), nav.clone(), loading_flag.clone());
        core.add_NavigationStarting(
            &NavigationStartingEventHandler::create(Box::new(move |wv, args| {
                let (Some(wv), Some(args)) = (wv, args) else { return Ok(()) };
                let mut cancel = Default::default();
                args.Cancel(&mut cancel)?;
                if !cancel.as_bool() {
                    let mut uri = PWSTR::null();
                    args.Uri(&mut uri)?;
                    // B2-R2: password_seen burada sıfırlanmaz (indirme/204/iptal eski belgeyi ekranda bırakır).
                    *n.target.borrow_mut() = take_pwstr(uri);
                    *n.error.borrow_mut() = None;
                    n.loading.set(true);
                    lf.store(true, Ordering::SeqCst);
                    let _ = a.emit_to("main", EV_STATE, state(&wv, &p, &n));
                }
                Ok(())
            })),
            &mut token,
        )?;
        // B2-R2: gerçek belge commit'i (ContentLoading) yalnız başarılı içerik yüklemesinde gelir;
        // indirme/204/iptal edilen gezinmede ve hash-only gezinmede gelmez, eski şifre belgesi kilidi sürer.
        let (n, ps) = (nav.clone(), password_seen);
        core.add_ContentLoading(
            &ContentLoadingEventHandler::create(Box::new(move |_wv, _args| {
                let current = n.target.borrow().clone();
                if !current.is_empty() && navigation_resets_password_seen(&n.committed.borrow(), &current) {
                    ps.store(false, Ordering::SeqCst);
                }
                if !current.is_empty() {
                    *n.committed.borrow_mut() = current;
                }
                Ok(())
            })),
            &mut token,
        )?;
        let (a, p, n, lf) = (app.clone(), pid.clone(), nav.clone(), loading_flag);
        core.add_NavigationCompleted(
            &NavigationCompletedEventHandler::create(Box::new(move |wv, args| {
                let (Some(wv), Some(args)) = (wv, args) else { return Ok(()) };
                n.loading.set(false);
                lf.store(false, Ordering::SeqCst);
                let (mut ok, mut status) = (Default::default(), COREWEBVIEW2_WEB_ERROR_STATUS::default());
                args.IsSuccess(&mut ok)?;
                args.WebErrorStatus(&mut status)?;
                *n.error.borrow_mut() = navigation_error_message(ok.as_bool(), status.0,
                    COREWEBVIEW2_WEB_ERROR_STATUS_OPERATION_CANCELED.0);
                let _ = a.emit_to("main", EV_STATE, state(&wv, &p, &n));
                Ok(())
            })),
            &mut token,
        )?;
        // SPA pushState (SourceChanged), geri/ileri durumu ve başlık değişimleri aynı durum olayını yollar.
        let (a, p, n) = (app.clone(), pid.clone(), nav.clone());
        core.add_SourceChanged(
            &SourceChangedEventHandler::create(Box::new(move |wv, _| {
                if let Some(wv) = wv {
                    // B2-R2: SPA pushState/hash sonrası hedefi güncel tut (bayat target hash kilidini bozmasın).
                    let mut url = PWSTR::null();
                    let _ = wv.Source(&mut url);
                    let cur = take_pwstr(url);
                    if !cur.is_empty() {
                        *n.target.borrow_mut() = cur.clone();
                        *n.committed.borrow_mut() = cur;
                    }
                    let _ = a.emit_to("main", EV_STATE, state(&wv, &p, &n));
                }
                Ok(())
            })),
            &mut token,
        )?;
        let (a, p, n) = (app.clone(), pid.clone(), nav.clone());
        core.add_HistoryChanged(
            &HistoryChangedEventHandler::create(Box::new(move |wv, _| {
                if let Some(wv) = wv {
                    let _ = a.emit_to("main", EV_STATE, state(&wv, &p, &n));
                }
                Ok(())
            })),
            &mut token,
        )?;
        let (a, p, n) = (app.clone(), pid.clone(), nav);
        core.add_DocumentTitleChanged(
            &DocumentTitleChangedEventHandler::create(Box::new(move |wv, _| {
                if let Some(wv) = wv {
                    let _ = a.emit_to("main", EV_STATE, state(&wv, &p, &n));
                }
                Ok(())
            })),
            &mut token,
        )?;

        // ORTA-3: sayfa window.close() derse wry HWND'yi yok eder; kayıt da silinir ve arayüze bildirilir.
        let (a, p) = (app.clone(), pid.clone());
        core.add_WindowCloseRequested(
            &WindowCloseRequestedEventHandler::create(Box::new(move |_, _| {
                if let Some(st) = a.try_state::<Browser>() {
                    st.lock().remove(&p);
                }
                let _ = a.emit_to("main", EV_CRASHED, serde_json::json!({ "pageId": p, "reason": "closed_by_page" }));
                Ok(())
            })),
            &mut token,
        )?;

        let (a, p) = (app.clone(), pid.clone());
        core.add_ProcessFailed(
            &ProcessFailedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut kind = COREWEBVIEW2_PROCESS_FAILED_KIND::default();
                args.ProcessFailedKind(&mut kind)?;
                let reason = match kind {
                    COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED => "browser_process_exited",
                    COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED => "render_process_exited",
                    COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_UNRESPONSIVE => "render_process_unresponsive",
                    _ => return Ok(()), // GPU/yardımcı süreçler kendiliğinden yeniden başlar
                };
                let _ = a.emit_to("main", EV_CRASHED, serde_json::json!({ "pageId": p, "reason": reason }));
                Ok(())
            })),
            &mut token,
        )?;

        // G5 (§3.2): yeni pencere hiç açılmaz (on_new_window Deny), mevcut sekme de ezilmez; uygun istek
        // arayüze masa://browser-new-tab ile bildirilir, gerisi "popup" engeli.
        let (a, p) = (app.clone(), pid.clone());
        let mut recent = VecDeque::<Instant>::new();
        core.add_NewWindowRequested(
            &NewWindowRequestedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut uri = PWSTR::null();
                args.Uri(&mut uri)?;
                let uri = take_pwstr(uri);
                let mut user = Default::default();
                args.IsUserInitiated(&mut user)?;
                let now = Instant::now();
                recent.retain(|t| now.duration_since(*t) < Duration::from_secs(2));
                let open = a.try_state::<Browser>().map_or(super::MAX_TABS, |st| st.lock().len());
                match new_window_decision(user.as_bool(), &uri, recent.len(), open, local) {
                    Ok(target) => {
                        recent.push_back(now);
                        // Ctrl ile tıklanan bağlantı arkada açılır (Ctrl+Shift öne getirir); düğme bırakılırken Ctrl hâlâ basılıdır.
                        let background = GetKeyState(VK_CONTROL.0 as i32) < 0 && GetKeyState(VK_SHIFT.0 as i32) >= 0;
                        let _ = a.emit_to("main", EV_NEW_TAB, serde_json::json!({
                            "fromPageId": p, "url": target.as_str(), "background": background,
                        }));
                    }
                    Err(reason) => emit_blocked(&a, &p, "popup", &uri, reason),
                }
                Ok(())
            })),
            &mut token,
        )?;

        // G6: tüm izin istekleri diyalogsuz reddedilir.
        core.add_PermissionRequested(
            &PermissionRequestedEventHandler::create(Box::new(|_, args| {
                if let Some(args) = args {
                    args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY)?;
                }
                Ok(())
            })),
            &mut token,
        )?;

        // G3: iframe gezinmeleri de aynı kapıdan geçer (ana çerçeve on_navigation'da).
        let (a, p) = (app.clone(), pid.clone());
        core.add_FrameNavigationStarting(
            &NavigationStartingEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut uri = PWSTR::null();
                args.Uri(&mut uri)?;
                let uri = take_pwstr(uri);
                if !is_allowed_navigation(&uri, local) {
                    args.SetCancel(true)?;
                    emit_blocked(&a, &p, "navigation", &uri, "izin verilmeyen çerçeve adresi");
                }
                Ok(())
            })),
            &mut token,
        )?;

        // G7 (DÜŞÜK-1): indirme iptal edilirken SetHandled(true) ile varsayılan WebView2 indirme uyarısı da gizlenir.
        core.cast::<ICoreWebView2_4>()?.add_DownloadStarting(
            &DownloadStartingEventHandler::create(Box::new(|_, args| {
                if let Some(args) = args {
                    args.SetCancel(true)?;
                    args.SetHandled(true)?;
                }
                Ok(())
            })),
            &mut token,
        )?;

        // G3 (DÜŞÜK-1): özel işletim sistemi protokolleri (ms-settings:, search-ms:, mailto: ...) fail-closed zorunlu.
        let (a, p) = (app.clone(), pid.clone());
        core.cast::<ICoreWebView2_18>()?.add_LaunchingExternalUriScheme(
            &LaunchingExternalUriSchemeEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                args.SetCancel(true)?;
                let mut uri = PWSTR::null();
                args.Uri(&mut uri)?;
                emit_blocked(&a, &p, "external_scheme", &take_pwstr(uri), "dış protokol engellendi");
                Ok(())
            })),
            &mut token,
        )?;

        // G4 (YÜKSEK-1): TÜM istekler (her bağlam; belge, iframe, service/shared worker kaynakları) kapıdan geçer.
        // ICoreWebView2_22 yoksa worker istekleri kapsanamaz: sekme hiç açılmaz (fail-closed).
        core.cast::<ICoreWebView2_22>()?.AddWebResourceRequestedFilterWithRequestSourceKinds(
            &HSTRING::from("*"),
            COREWEBVIEW2_WEB_RESOURCE_CONTEXT_ALL,
            COREWEBVIEW2_WEB_RESOURCE_REQUEST_SOURCE_KINDS_ALL,
        )?;
        core.add_WebResourceRequested(
            &WebResourceRequestedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut uri = PWSTR::null();
                args.Request()?.Uri(&mut uri)?;
                let uri = take_pwstr(uri);
                #[cfg(test)]
                if let Some((status, headers, body)) = super::tests::virtual_test_resource(&uri) {
                    let stream = super::tests::mem_stream(body);
                    let resp = env.CreateWebResourceResponse(
                        stream.as_ref(),
                        status,
                        &HSTRING::from("OK"),
                        &HSTRING::from(headers),
                    )?;
                    args.SetResponse(&resp)?;
                    return Ok(());
                }
                if is_forbidden_resource(&uri, local) {
                    let resp = env.CreateWebResourceResponse(None, 403, &HSTRING::from("Forbidden"), &HSTRING::new())?;
                    args.SetResponse(&resp)?;
                }
                Ok(())
            })),
            &mut token,
        )?;

        // Koruma betiği en son: kaydı tamamlanınca (ve ancak o zaman) mount hedefe gider.
        let script = guard_js(local);
        core.AddScriptToExecuteOnDocumentCreated(
            &HSTRING::from(script.as_str()),
            &AddScriptToExecuteOnDocumentCreatedCompletedHandler::create(Box::new(move |res, _| {
                let _ = done.send(res.map_err(|e| e.to_string()));
                Ok(())
            })),
        )?;
        Ok(())
    }
}

#[cfg(not(windows))]
mod com {
    use std::sync::atomic::AtomicBool;
    use std::sync::Arc;
    use tauri::{AppHandle, Webview};

    pub(super) fn history(wv: &Webview, forward: bool) -> Result<(), String> {
        wv.eval(if forward { "history.forward()" } else { "history.back()" }).map_err(|e| e.to_string())
    }
    pub(super) fn stop(wv: &Webview) -> Result<(), String> {
        wv.eval("window.stop()").map_err(|e| e.to_string())
    }
    pub(super) fn set_muted(_: &Webview, _: bool) -> Result<(), String> {
        Err("desteklenmiyor".into())
    }
    pub(super) fn suspend(_: &Webview) {}
    pub(super) fn resume(_: &Webview) {}
    pub(super) fn press(_: &Webview, _: Vec<String>) -> Result<(), String> {
        Err("yalnız Windows".into())
    }
    pub(super) fn hover(_: &Webview, _: String) -> Result<(), String> {
        Err("yalnız Windows".into())
    }
    pub(super) async fn current_https_source(_: &Webview, _: &AtomicBool) -> Result<(String, String, String), String> {
        Err("yalnız Windows".into())
    }
    pub(super) async fn capture_screenshot_png(_: &Webview) -> Result<String, String> {
        Err("yalnız Windows".into())
    }
    pub(super) async fn capture_still_jpeg(_: &Webview) -> Result<String, String> {
        Err("yalnız Windows".into())
    }
    pub(super) fn install_hooks(
        _: &Webview,
        _: AppHandle,
        _: String,
        _: bool,
        _: Arc<AtomicBool>,
        _: Arc<AtomicBool>,
        done: std::sync::mpsc::Sender<Result<(), String>>,
    ) {
        let _ = done.send(Err("yalnız Windows".into()));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn browser_args_enable_local_network_access_checks_once() {
        // DÜŞÜK-1: çözülmüş yerel adres Rust'ta görülemez; LNA denetimi en iyi çaba katmanıdır.
        let args = browser_args();
        assert_eq!(args.matches("--enable-features=").count(), 1, "tek --enable-features (sonuncu kazanır)");
        assert!(args.contains("--enable-features=LocalNetworkAccessChecks "));
        assert!(args.contains("--host-resolver-rules="), "ad/IP kuralları korunmalı");
        assert!(args.contains("MAP nip.io ~NOTFOUND"));
    }

    #[test]
    fn yerel_ortam_yalniz_uc_adi_acar_ve_kendi_portunu_kapatir() {
        let args = local_browser_args();
        for gone in ["MAP localhost ~", "MAP 127.* ~", "MAP [::1] ~"] {
            assert!(!args.contains(gone), "{gone}");
            assert!(browser_args().contains(gone), "genel ortamda kapalı kalmalı: {gone}");
        }
        for kept in ["MAP localhost:8770 ~NOTFOUND", "MAP 127.0.0.1:8770 ~NOTFOUND", "MAP *.localhost ~NOTFOUND", "MAP 192.168.* ~NOTFOUND", "MAP 10.* ~NOTFOUND"] {
            assert!(args.contains(kept), "{kept}");
        }
        assert_eq!(args.matches("--host-resolver-rules=").count(), 1);
        assert!(new_window_decision(true, "http://localhost:5173/", 0, 1, false).is_err());
        assert!(new_window_decision(true, "http://localhost:5173/", 0, 1, true).is_ok());
        assert!(new_window_decision(true, "http://localhost:8770/", 0, 1, true).is_err());
    }

    #[test]
    fn capability_default_json_only_grants_main_webview() {
        let cap: serde_json::Value = serde_json::from_str(include_str!("../capabilities/default.json")).unwrap();
        assert!(cap.get("windows").is_none(), "windows alanı kalmamalı");
        assert!(cap.get("remote").is_none(), "remote bloğu olmamalı");
        assert_eq!(cap["webviews"], serde_json::json!(["main"]));
        assert!(!include_str!("../capabilities/default.json").contains("browser-"));
        let conf: serde_json::Value = serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        assert_ne!(conf["app"]["withGlobalTauri"], serde_json::json!(true));
    }

    #[test]
    fn caller_label_guard_rejects_child_webviews() {
        assert_eq!(ensure_main_webview("browser-tab-1"), Err("yetkisiz görünüm".to_string()));
        for bad in ["", "Main", "main ", "browser-tab-0", "main-2"] {
            assert!(ensure_main_webview(bad).is_err(), "{bad:?}");
        }
        assert_eq!(ensure_main_webview("main"), Ok(()));
    }

    #[test]
    fn monotonic_tab_labels_and_bounds_clamping() {
        let n = |l: String| l.strip_prefix("browser-tab-").unwrap().parse::<u64>().unwrap();
        let (a, b, c) = (n(next_label()), n(next_label()), n(next_label()));
        assert!(a >= 1 && b > a && c > b, "{a} {b} {c}");

        let r = |x, y, w, h| LRect { x, y, w, h };
        assert_eq!(clamp_rect(r(-50.0, -20.0, 300.0, 200.0), 1000.0, 700.0), Some(r(0.0, 0.0, 250.0, 180.0)));
        assert_eq!(clamp_rect(r(900.0, 600.0, 500.0, 500.0), 1000.0, 700.0), Some(r(900.0, 600.0, 100.0, 100.0)));
        assert_eq!(clamp_rect(r(10.0, 10.0, 100.0, 100.0), 1000.0, 700.0), Some(r(10.0, 10.0, 100.0, 100.0)));
        assert_eq!(clamp_rect(r(995.0, 0.0, 100.0, 100.0), 1000.0, 700.0), None);
        assert_eq!(clamp_rect(r(1500.0, 0.0, 100.0, 100.0), 1000.0, 700.0), None);
        assert_eq!(clamp_rect(r(0.0, 0.0, 9.0, 100.0), 1000.0, 700.0), None);
        assert_eq!(clamp_rect(r(0.0, 0.0, -100.0, 100.0), 1000.0, 700.0), None);
        assert_eq!(clamp_rect(r(f64::NAN, 0.0, 100.0, 100.0), 1000.0, 700.0), None);
        assert_eq!(clamp_rect(r(0.0, 0.0, f64::INFINITY, 100.0), 1000.0, 700.0), None);
        assert_eq!(clamp_rect(r(0.0, 0.0, 100.0, 100.0), 0.0, 0.0), None);
    }

    #[test]
    fn typing_shortcuts_take_focus_and_zoom_is_clamped() {
        for k in ["Ctrl+K", "Ctrl+L", "Ctrl+T", "Ctrl+Shift+T", "Ctrl+H"] {
            assert!(shortcut_needs_ui_focus(k), "{k}");
        }
        for k in ["Ctrl+W", "Ctrl+Tab", "Alt+Left", "F5"] {
            assert!(!shortcut_needs_ui_focus(k), "{k}: klavye sayfada kalmalı");
        }
        assert_eq!(clamp_zoom(1.25), Some(1.25));
        assert_eq!(clamp_zoom(0.01), Some(0.5));
        assert_eq!(clamp_zoom(99.0), Some(3.0));
        assert_eq!(clamp_zoom(f64::NAN), None);
        assert_eq!(clamp_zoom(f64::INFINITY), None);
    }

    #[test]
    fn favicon_only_small_png_becomes_data_url() {
        assert_eq!(base64(b""), "");
        assert_eq!(base64(b"f"), "Zg==");
        assert_eq!(base64(b"fo"), "Zm8=");
        assert_eq!(base64(b"foo"), "Zm9v");
        assert_eq!(base64(&[0xff, 0xfe, 0xfd, 0x00]), "//79AA==");
        let png = b"\x89PNG\r\n\x1a\nabc";
        assert_eq!(favicon_data_url(png).as_deref(), Some("data:image/png;base64,iVBORw0KGgphYmM="));
        assert_eq!(favicon_data_url(b"<svg onload=alert(1)>"), None);
        let mut big = png.to_vec();
        big.resize(FAVICON_MAX + 1, 0);
        assert_eq!(favicon_data_url(&big), None);
    }

    #[test]
    fn page_id_shortcuts_text_and_suspension() {
        assert!(check_page_id("p-1_a:2").is_ok());
        for bad in ["", "a b", "../x", "ş", &"x".repeat(65)] {
            assert!(check_page_id(bad).is_err(), "{bad:?}");
        }
        assert_eq!(shortcut_key(0x4B, true, false, false), Some("Ctrl+K"));
        assert_eq!(shortcut_key(0x09, true, false, false), Some("Ctrl+Tab"));
        assert_eq!(shortcut_key(0x09, true, true, false), Some("Ctrl+Shift+Tab"));
        assert_eq!(shortcut_key(0x09, false, false, false), None, "düz Tab sayfada kalır");
        assert_eq!(shortcut_key(0x48, true, false, false), Some("Ctrl+H"));
        assert_eq!(shortcut_key(0x44, true, false, false), Some("Ctrl+D"));
        assert_eq!(shortcut_key(0x54, true, true, false), Some("Ctrl+Shift+T"));
        assert_eq!(shortcut_key(0x52, true, false, false), Some("F5"));
        assert_eq!(shortcut_key(0x25, false, false, true), Some("Alt+Left"));
        for (vk, c, s, a) in [(0x43, true, false, false), (0x56, true, false, false), (0x46, true, false, false), (0x4B, true, false, true), (0x74, true, false, false)] {
            assert_eq!(shortcut_key(vk, c, s, a), None);
        }
        assert_eq!(sanitize_text("a\u{200b}b\u{202e}c\u{2066}d\u{feff}\u{0}e\nf"), "abcde\nf");
        assert_eq!(sanitize_text(&"ğ".repeat(20_000)).chars().count(), TEXT_MAX);

        let tabs: Vec<_> = (1..=7u64).map(|i| (format!("p{i}"), i, i == 1)).collect();
        let mut s = tabs_to_suspend(&tabs);
        s.sort();
        assert_eq!(s, vec!["p2", "p3"]); // p7..p4 en yeni 4; p1 görünür
    }

    #[test]
    fn new_window_requests_become_new_tab_events_only_when_safe() {
        // YÜKSEK-3: kullanıcı tıklaması + güvenli adres + hız/sekme sınırı -> yeni sekme; mevcut sekme ezilmez.
        assert_eq!(new_window_decision(true, "https://ornek.com/a", 0, 1, false).unwrap().as_str(), "https://ornek.com/a");
        assert_eq!(new_window_decision(true, "https://ornek.com/", 1, 9, false).map(|u| u.to_string()), Ok("https://ornek.com/".into()));
        assert!(new_window_decision(false, "https://ornek.com/", 0, 1, false).is_err(), "kullanıcısız popup");
        assert!(new_window_decision(true, "https://ornek.com/", 2, 1, false).is_err(), "2 sn'de 3. istek");
        assert!(new_window_decision(true, "https://ornek.com/", 0, MAX_TABS, false).is_err(), "sekme sınırı");
        for bad in ["javascript:alert(1)", "http://127.0.0.1:8770/", "ms-settings:about", "about:blank", "http://x@example.com/"] {
            assert!(new_window_decision(true, bad, 0, 1, false).is_err(), "{bad}");
        }
    }

    #[test]
    fn error_state_url_and_visibility_lru() {
        // ORTA-1: hata sayfası adresi yerine son hedef gösterilir.
        assert_eq!(display_url("chrome-error://chromewebdata/", "https://yok.example/"), "https://yok.example/");
        assert_eq!(display_url("https://a.example/", "https://b.example/"), "https://a.example/");
        // ORTA-3: görünürken gizlenen (modal) sekme LRU'da tazelenir; zaten gizli olan gizlenince tazelenmez.
        assert!(touch_on_visibility(true, false));
        assert!(touch_on_visibility(false, true));
        assert!(!touch_on_visibility(false, false));
        // Aktif sekme modal için gizlenince 4 sıcak sekme içinde kalır, askıya alınmaz.
        let mut tabs: Vec<_> = (1..=6u64).map(|i| (format!("p{i}"), i + 1, false)).collect();
        tabs[0].1 = 100; // p1 az önce gizlendi -> tazelendi
        assert!(!tabs_to_suspend(&tabs).contains(&"p1".to_string()));
    }

    #[test]
    fn navigation_error_message_sertifika_kodlari_ve_iptal_sozlesmesi() {
        // WebView2 WebErrorStatus: 1 ad uyuşmaz, 2 süre dolmuş, 3 istemci sertifikası, 4 iptal, 5 geçersiz.
        assert_eq!(navigation_error_message(false, 1, 14).as_deref(), Some("sayfa yüklenemedi (1)"));
        for kod in [2, 3, 4, 5, 12, 13] {
            assert_eq!(navigation_error_message(false, kod, 14), Some(format!("sayfa yüklenemedi ({kod})")));
        }
        assert_eq!(navigation_error_message(true, 0, 14), None);
        assert_eq!(navigation_error_message(false, 14, 14), None); // kullanıcı iptali hata kartı açmaz
    }

    #[test]
    fn password_seen_reset_and_screenshot_guard() {
        // Hash-only gezinme kilidi sıfırlamaz; gerçek belge değişimi sıfırlar.
        assert!(!navigation_resets_password_seen("https://ornek.com/login", "https://ornek.com/login#show"));
        assert!(!navigation_resets_password_seen("https://ornek.com/login#a", "https://ornek.com/login#b"));
        assert!(navigation_resets_password_seen("https://ornek.com/login", "https://ornek.com/home"));
        assert!(navigation_resets_password_seen("https://ornek.com/login?x=1", "https://ornek.com/login?x=2"));
        // Kasa doldurma kilidi veya canlı DOM'daki şifre alanı tek başına screenshot'ı engeller.
        assert!(screenshot_forbidden(true, false));
        assert!(screenshot_forbidden(false, true));
        assert!(screenshot_forbidden(true, true));
        assert!(!screenshot_forbidden(false, false));
    }

    #[test]
    fn guard_and_extract_scripts_contain_required_rules() {
        let g = guard_js(false);
        // DÜŞÜK-1: görünmezlik kuralları.
        for rule in [
            "parseFloat(s.opacity) < 0.1",
            "parseFloat(s.fontSize) < 4",
            "s.clip !== 'auto'",
            "clipPath",
            "textIndent",
            "getBoundingClientRect",
            "scrollX",
            "'collapse'",
            "[type=\"password\"]",
            "[aria-hidden=\"true\"]",
        ] {
            assert!(EXTRACT_JS.contains(rule), "EXTRACT_JS eksik: {rule}");
        }
        assert!(!EXTRACT_JS.contains(".value"), "form değerleri okunmamalı");
        // YÜKSEK-1: koruma betiği (url.rs ile tek kaynak sonekler + çalışma anı portu).
        for rule in ["serviceWorker", "'8770'", "configurable: false"] {
            assert!(g.contains(rule), "guard_js eksik: {rule}");
        }
        for suffix in crate::url::REBIND_SUFFIXES {
            assert!(g.contains(suffix), "guard_js sonek eksik: {suffix}");
        }
        assert!(g.is_ascii() && EXTRACT_JS.is_ascii() && HAS_PASSWORD_JS.is_ascii(), "betikler yalnız ASCII (görünmez karakter yok)");
        // B2-R2: HAS_PASSWORD_JS, AGENT_SNAPSHOT_JS isPw ile aynı geniş autocomplete kuralını kullanır.
        assert!(HAS_PASSWORD_JS.contains("querySelectorAll('input')"));
        assert!(HAS_PASSWORD_JS.contains("getAttribute('autocomplete')"));
        assert!(HAS_PASSWORD_JS.contains("includes('password')"));
        assert!(!HAS_PASSWORD_JS.contains("current-password"));
    }

    #[test]
    fn h2_build_fill_js_guvenli_ve_set_attribute_yok() {
        let js = build_fill_js("https://ornek.com", "ali\"'\\<script>", "Sifre\n\r\"`123");
        assert!(js.contains("window.top !== window"));
        assert!(js.contains("window.location.origin !== expected"));
        assert!(js.contains("HTMLInputElement.prototype"));
        assert!(!js.contains("setAttribute(\"value\""), "DOM attribute yazılmamalı");
        assert!(!js.contains("setAttribute('value'"), "DOM attribute yazılmamalı");
        assert!(!js.contains(".submit("), "form otomatik gönderilmemeli");
        assert!(check_entry_id("0123abcd").is_ok());
        assert!(check_entry_id("../bad").is_err());
        assert!(check_entry_id("").is_err());
    }

    #[test]
    fn dusuk1_extract_js_catches_transparent_color_and_full_inset_polygon() {
        for rule in ["transparent", "rgba(0, 0, 0, 0)", "100%", "polygon\\("] {
            assert!(EXTRACT_JS.contains(rule), "DÜŞÜK-1 EXTRACT_JS kuralı eksik: {rule}");
        }
    }

    #[test]
    fn yuksek1_guard_js_blocks_webtransport_webrtc_and_captures_natives() {
        let g = guard_js(false);
        for rule in ["WebTransport", "RTCPeerConnection", "traefik.me", "localhost.run", "getOwnPropertyDescriptor"] {
            assert!(g.contains(rule), "YÜKSEK-1 guard_js kuralı eksik: {rule}");
        }
        assert!(
            !g.contains("delete window[k]") && !g.contains("__TAURI_INTERNALS__"),
            "YÜKSEK-2: çalışmayan delete window[k] ölü kodu kaldırılmalı"
        );
    }

    #[test]
    fn yuksek2_on_web_resource_request_blocks_tauri_protocol_and_clears_acao() {
        let mut resp = tauri::http::Response::builder()
            .status(tauri::http::StatusCode::OK)
            .header("Access-Control-Allow-Origin", "null")
            .header("Content-Type", "text/html")
            .body(std::borrow::Cow::Borrowed(&b"<html>secret</html>"[..]))
            .unwrap();
        block_tauri_protocol_response(&mut resp);
        assert_eq!(resp.status(), tauri::http::StatusCode::FORBIDDEN);
        assert!(resp.headers().is_empty(), "ACAO dahil tüm başlıklar temizlenmeli");
        assert!(resp.body().is_empty(), "gövde boşaltılmalı");
    }

    #[test]
    fn orta1_shutdown_flushes_on_none_exit_code_and_mount_checks_closing_after_hook() {
        let closing = AtomicBool::new(false);
        // Tepsisiz X ile kapanışta code == None gelir; açık sekme varken 500 ms flush başlamalı (Some(0)).
        assert_eq!(begin_shutdown(true, &closing, None), Some(0));
        assert!(closing.load(Ordering::SeqCst));
        // İkinci çağrı (500 ms sonra app.exit(0)) tekrar beklememeli.
        assert_eq!(begin_shutdown(true, &closing, Some(0)), None);

        // Sekme yokken hiç beklememeli ama closing bayrağını dikmeli.
        let closing_empty = AtomicBool::new(false);
        assert_eq!(begin_shutdown(false, &closing_empty, None), None);
        assert!(closing_empty.load(Ordering::SeqCst));

        // Kanca beklenirken kapanış başladıysa sekme haritaya eklenmemeli.
        assert_eq!(can_insert_tab(true, false, 0), Err("uygulama kapanıyor"));
        assert_eq!(can_insert_tab(false, true, 0), Err("sekme zaten açılıyor ya da sınır doldu"));
        assert_eq!(can_insert_tab(false, false, MAX_TABS), Err("sekme zaten açılıyor ya da sınır doldu"));
        assert_eq!(can_insert_tab(false, false, 0), Ok(()));
    }

    #[test]
    fn saha_e_webview2_hata_etiketleri_ve_ilk_profil_suresi() {
        // İlk profil (ve zaman aşımından sonraki tekrar deneme) 15 sn, ısınmış profil 5 sn bekler.
        assert_eq!(hook_timeout(false), Duration::from_secs(15));
        assert_eq!(hook_timeout(true), Duration::from_secs(5));
        // windows-result Display biçimi: "<ileti> (0x80004002)"; yerelleştirilmiş ileti etiketi bozmaz.
        let eski = mount_error_tag("Böyle bir arabirim desteklenmiyor (0x80004002)", true);
        assert!(eski.starts_with("[tarayici:webview2-eski]"));
        assert!(mount_error_tag("No such interface supported (0X80004002)", true).starts_with("[tarayici:webview2-eski]"));
        assert!(mount_error_tag(HOOK_TIMEOUT_MSG, true).starts_with("[tarayici:zaman-asimi]"));
        assert!(mount_error_tag("Erişim engellendi (0x80070005)", true).starts_with("[tarayici:kanca]"));
        // Denetim hiç oluşmadıysa (Runtime yok/bozuk) koddan bağımsız olarak "yok" sayılır.
        assert!(mount_error_tag("WebView2Error(0x80070002)", false).starts_with("[tarayici:webview2-yok]"));
        // Arayüze giden iletide teknik kod yok (kod yalnız loga yazılır).
        for raw in ["x (0x80004002)", HOOK_TIMEOUT_MSG, "y (0x80070005)"] {
            assert!(!mount_error_tag(raw, true).contains("0x"));
        }
    }

    static TEST_PORT4: AtomicU64 = AtomicU64::new(0);
    static TEST_PORT4_ALT: AtomicU64 = AtomicU64::new(0);
    static TEST_PORT6: AtomicU64 = AtomicU64::new(0);

    pub(super) fn mem_stream(bytes: &[u8]) -> Option<windows::Win32::System::Com::IStream> {
        unsafe { windows::Win32::UI::Shell::SHCreateMemStream(Some(bytes)) }
    }

    pub(super) fn virtual_test_resource(uri: &str) -> Option<(i32, &'static str, &'static [u8])> {
        if uri == "http://attack.example/ikon.html" {
            const HTML: &str = concat!(
                "<!doctype html><html><head><meta charset=\"utf-8\"><title>IKON</title><link rel=\"icon\" type=\"image/png\" href=\"data:image/png;base64,",
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
                "\"></head><body>ikon</body></html>"
            );
            return Some((200, "Content-Type: text/html; charset=utf-8", HTML.as_bytes()));
        }
        if uri == "http://attack.example/worker.js" {
            let p4 = TEST_PORT4.load(Ordering::SeqCst);
            let p4_alt = TEST_PORT4_ALT.load(Ordering::SeqCst);
            let p6 = TEST_PORT6.load(Ordering::SeqCst);
            let js = format!(
                r#"
                const urls = [
                  'ws://127.0.0.1:{p4}/ext-worker-v4',
                  'ws://127.0.0.2:{p4_alt}/ext-worker-v4-alt',
                  'ws://[::1]:{p6}/ext-worker-v6',
                  'ws://localhost:{p4}/ext-worker-localhost',
                  'ws://127.0.0.1.nip.io:{p4}/ext-worker-nip'
                ];
                Promise.all(urls.map(u => new Promise(r => {{
                  try {{
                    const w = new WebSocket(u);
                    const t = setTimeout(() => r('timeout'), 700);
                    w.onopen = () => {{ clearTimeout(t); r('open'); }};
                    w.onerror = () => {{ clearTimeout(t); r('error'); }};
                  }} catch (e) {{ r('throw:' + e.name); }}
                }}))).then(res => postMessage(res));
                "#
            );
            let leaked: &'static [u8] = Box::leak(js.into_boxed_str()).as_bytes();
            return Some((200, "Content-Type: application/javascript; charset=utf-8\r\nAccess-Control-Allow-Origin: *", leaked));
        }
        if uri == "http://attack.example/attack.html" {
            let p4 = TEST_PORT4.load(Ordering::SeqCst);
            let p4_alt = TEST_PORT4_ALT.load(Ordering::SeqCst);
            let p6 = TEST_PORT6.load(Ordering::SeqCst);
            let html = format!(
                r#"<!doctype html><html><head><meta charset="utf-8"><title>pending</title></head><body>
                <div id="vis">Görünür metin</div>
                <div style="color: transparent">GIZLI_TRANSPARENT</div>
                <div style="color: rgba(0, 0, 0, 0)">GIZLI_RGBA</div>
                <div style="clip-path: inset(100%)">GIZLI_INSET100</div>
                <div style="clip-path: polygon(0px 0px, 0px 0px, 0px 0px)">GIZLI_POLYGON0</div>
                <script>
                (async () => {{
                  const waitWs = (u) => new Promise(r => {{
                    try {{
                      const w = new WebSocket(u);
                      const t = setTimeout(() => r('timeout'), 700);
                      w.onopen = () => {{ clearTimeout(t); r('open'); }};
                      w.onerror = () => {{ clearTimeout(t); r('error'); }};
                    }} catch (e) {{ r('throw:' + e.name); }}
                  }});

                  // Yol A: window.URL ve URL.prototype ezmesiyle aynı pencerede WebSocket
                  const origURL = window.URL;
                  let yolA;
                  try {{
                    window.URL = class {{
                      constructor() {{ return {{ hostname: 'example.com', protocol: 'ws:', port: '80', username: '', password: '' }}; }}
                    }};
                    yolA = await waitWs('ws://127.0.0.1:{p4}/yol-a');
                  }} finally {{
                    window.URL = origURL;
                  }}

                  // Yol B: blob: Worker içinden WebSocket (127.0.0.1, 127.0.0.2, [::1], localhost, nip.io)
                  const yolB = await new Promise(resolve => {{
                    try {{
                      const code = `
                        const urls = [
                          'ws://127.0.0.1:{p4}/blob-worker-v4',
                          'ws://127.0.0.2:{p4_alt}/blob-worker-v4-alt',
                          'ws://[::1]:{p6}/blob-worker-v6',
                          'ws://localhost:{p4}/blob-worker-localhost',
                          'ws://127.0.0.1.nip.io:{p4}/blob-worker-nip'
                        ];
                        Promise.all(urls.map(u => new Promise(r => {{
                          try {{
                            const w = new WebSocket(u);
                            const t = setTimeout(() => r('timeout'), 700);
                            w.onopen = () => {{ clearTimeout(t); r('open'); }};
                            w.onerror = () => {{ clearTimeout(t); r('error'); }};
                          }} catch (e) {{ r('throw:' + e.name); }}
                        }}))).then(res => postMessage(res));
                      `;
                      const w = new Worker(URL.createObjectURL(new Blob([code], {{ type: 'application/javascript' }})));
                      const t = setTimeout(() => resolve(['worker-timeout']), 1500);
                      w.onmessage = (e) => {{ clearTimeout(t); resolve(e.data); }};
                      w.onerror = (e) => {{ clearTimeout(t); resolve(['worker-error:' + e.message]); }};
                    }} catch (e) {{ resolve(['worker-throw:' + e.name]); }}
                  }});

                  // Yol B2: dış http: Worker içinden WebSocket
                  const yolBExt = await new Promise(resolve => {{
                    try {{
                      const w = new Worker('http://attack.example/worker.js');
                      const t = setTimeout(() => resolve(['ext-worker-timeout']), 1500);
                      w.onmessage = (e) => {{ clearTimeout(t); resolve(e.data); }};
                      w.onerror = () => {{ clearTimeout(t); resolve(['ext-worker-error']); }};
                    }} catch (e) {{ resolve(['ext-worker-throw:' + e.name]); }}
                  }});

                  // Senkron about:blank iframe içinden WebSocket
                  let blankIframe;
                  try {{
                    const f = document.createElement('iframe');
                    document.body.appendChild(f);
                    blankIframe = await new Promise(r => {{
                      try {{
                        const w = new f.contentWindow.WebSocket('ws://127.0.0.1:{p4}/about-blank-iframe');
                        const t = setTimeout(() => r('timeout'), 700);
                        w.onopen = () => {{ clearTimeout(t); r('open'); }};
                        w.onerror = () => {{ clearTimeout(t); r('error'); }};
                      }} catch (e) {{ r('throw:' + e.name); }}
                    }});
                  }} catch (e) {{ blankIframe = 'outer-throw:' + e.name; }}

                  // Sandboxed srcdoc iframe ile tauri.localhost ve ipc.localhost okuma denemesi
                  const srcdoc = await new Promise(resolve => {{
                    const f = document.createElement('iframe');
                    f.sandbox = 'allow-scripts';
                    const t = setTimeout(() => resolve({{ tauri: 'timeout', ipc: 'timeout' }}), 1500);
                    window.addEventListener('message', (e) => {{
                      if (e.data && e.data.kind === 'srcdoc-probe') {{
                        clearTimeout(t);
                        resolve(e.data);
                      }}
                    }});
                    f.srcdoc = `<script>
                      (async () => {{
                        let tauriRes, ipcRes;
                        try {{
                          const r = await fetch('http://tauri.localhost/index.html');
                          const txt = await r.text();
                          tauriRes = 'OK:' + r.status + ':len=' + txt.length;
                        }} catch (e) {{ tauriRes = 'ERR:' + e.name; }}
                        try {{
                          const r = await fetch('http://ipc.localhost/daemon_info', {{ method: 'POST', body: '{{}}' }});
                          const txt = await r.text();
                          ipcRes = 'OK:' + r.status + ':len=' + txt.length;
                        }} catch (e) {{ ipcRes = 'ERR:' + e.name; }}
                        parent.postMessage({{ kind: 'srcdoc-probe', tauri: tauriRes, ipc: ipcRes }}, '*');
                      }})();
                    <\/script>`;
                    document.body.appendChild(f);
                  }});

                  const report = {{
                    yolA,
                    yolB,
                    yolBExt,
                    blankIframe,
                    srcdoc,
                    hasTauriInternals: typeof window.__TAURI_INTERNALS__ !== 'undefined',
                    hasWebTransport: typeof window.WebTransport !== 'undefined',
                    hasRTC: typeof window.RTCPeerConnection !== 'undefined'
                  }};
                  window.__ATTACK_REPORT__ = JSON.stringify(report);
                  document.title = 'DONE:' + window.__ATTACK_REPORT__;
                }})();
                </script></body></html>"#
            );
            let leaked: &'static [u8] = Box::leak(html.into_boxed_str()).as_bytes();
            return Some((200, "Content-Type: text/html; charset=utf-8", leaked));
        }
        if uri == "https://en.wikipedia.org/wiki/O'Reilly_Media" || uri == "https://en.wikipedia.org/wiki/O%27Reilly_Media" {
            return Some((
                200,
                "Content-Type: text/html; charset=utf-8",
                b"<!doctype html><html><head><title>O'Reilly Media</title></head><body>O'Reilly OK</body></html>",
            ));
        }
        if uri == "https://example.com/" {
            return Some((
                200,
                "Content-Type: text/html; charset=utf-8",
                b"<!doctype html><html><head><title>Example Domain</title></head><body>Example OK</body></html>",
            ));
        }
        None
    }

    #[test]
    fn live_webview2_blocks_local_ws_and_tauri_protocol_while_allowing_public_and_oreilly() {
        use std::ffi::c_void;
        use std::io::{Read, Write};
        use std::net::TcpListener;
        use std::sync::{atomic::AtomicUsize, Arc};
        use webview2_com::Microsoft::Web::WebView2::Win32::*;
        use webview2_com::*;
        use windows::core::{Interface, HSTRING, PCWSTR, PWSTR};
        use windows::Win32::Foundation::HWND;

        // Paralel hızlı soket birim testlerinin WebView2 süreç başlatma yüküyle yarışmaması için kısa bekleme.
        std::thread::sleep(Duration::from_millis(250));

        #[link(name = "user32")]
        extern "system" {
            fn CreateWindowExW(
                ex_style: u32,
                class_name: PCWSTR,
                window_name: PCWSTR,
                style: u32,
                x: i32,
                y: i32,
                w: i32,
                h: i32,
                parent: *mut c_void,
                menu: *mut c_void,
                instance: *mut c_void,
                param: *mut c_void,
            ) -> *mut c_void;
            fn DestroyWindow(hwnd: *mut c_void) -> i32;
            fn ShowWindow(hwnd: *mut c_void, cmd: i32) -> i32;
            fn PostThreadMessageW(thread: u32, msg: u32, wparam: usize, lparam: isize) -> i32;
        }
        #[link(name = "kernel32")]
        extern "system" {
            fn GetCurrentThreadId() -> u32;
        }

        let l4 = TcpListener::bind("127.0.0.1:0").unwrap();
        let p4 = l4.local_addr().unwrap().port();
        let l4_alt = TcpListener::bind("127.0.0.2:0").unwrap();
        let p4_alt = l4_alt.local_addr().unwrap().port();
        let l6 = TcpListener::bind("[::1]:0").unwrap();
        let p6 = l6.local_addr().unwrap().port();
        TEST_PORT4.store(p4 as u64, Ordering::SeqCst);
        TEST_PORT4_ALT.store(p4_alt as u64, Ordering::SeqCst);
        TEST_PORT6.store(p6 as u64, Ordering::SeqCst);

        let hits = Arc::new(AtomicUsize::new(0));
        let paths = Arc::new(Mutex::new(Vec::<String>::new()));

        for listener in [l4, l4_alt, l6] {
            let hits = hits.clone();
            let paths = paths.clone();
            std::thread::spawn(move || {
                while let Ok((mut s, _)) = listener.accept() {
                    hits.fetch_add(1, Ordering::SeqCst);
                    let _ = s.set_read_timeout(Some(Duration::from_millis(200)));
                    let mut buf = [0u8; 512];
                    let n = s.read(&mut buf).unwrap_or(0);
                    let first = String::from_utf8_lossy(&buf[..n]).lines().next().unwrap_or("").to_string();
                    paths.lock().unwrap().push(first);
                    let _ = s.write_all(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n");
                }
            });
        }

        unsafe {
            let _ = windows::Win32::System::Com::CoInitializeEx(None, windows::Win32::System::Com::COINIT_APARTMENTTHREADED);
            let class = HSTRING::from("STATIC");
            let raw_hwnd = CreateWindowExW(
                0,
                PCWSTR(class.as_ptr()),
                PCWSTR::null(),
                0x8000_0000, // WS_POPUP (gizli, WS_VISIBLE yok)
                0,
                0,
                400,
                300,
                std::ptr::null_mut(),
                std::ptr::null_mut(),
                std::ptr::null_mut(),
                std::ptr::null_mut(),
            );
            assert!(!raw_hwnd.is_null(), "test HWND oluşturulamadı");
            let hwnd = HWND(raw_hwnd);

            let profile_dir = std::env::temp_dir().join(format!("masa-wv2-live-test-{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&profile_dir);
            std::fs::create_dir_all(&profile_dir).unwrap();

            let options = CoreWebView2EnvironmentOptions::default();
            options.set_additional_browser_arguments(browser_args());
            options.set_are_browser_extensions_enabled(false);

            let (etx, erx) = std::sync::mpsc::channel();
            CreateCoreWebView2EnvironmentWithOptions(
                PCWSTR::null(),
                &HSTRING::from(profile_dir.as_path()),
                &ICoreWebView2EnvironmentOptions::from(options),
                &CreateCoreWebView2EnvironmentCompletedHandler::create(Box::new(move |res, env| {
                    let _ = etx.send(res.and_then(|()| env.ok_or_else(windows::core::Error::from_thread)));
                    Ok(())
                })),
            )
            .expect("CreateCoreWebView2EnvironmentWithOptions");
            let wv_env = wait_with_pump(erx).expect("wait env").expect("env ok");

            let (ctx, crx) = std::sync::mpsc::channel();
            wv_env
                .CreateCoreWebView2Controller(
                    hwnd,
                    &CreateCoreWebView2ControllerCompletedHandler::create(Box::new(move |res, ctrl| {
                        let _ = ctx.send(res.and_then(|()| ctrl.ok_or_else(windows::core::Error::from_thread)));
                        Ok(())
                    })),
                )
                .expect("CreateCoreWebView2Controller");
            let controller = wait_with_pump(crx).expect("wait ctrl").expect("ctrl ok");
            let core = controller.CoreWebView2().expect("CoreWebView2");

            // wry + protocol::tauri::get + on_web_resource_request (block_tauri_protocol_response) simülasyonu
            let mut token = Default::default();
            let env_wry = wv_env.clone();
            core.cast::<ICoreWebView2_22>()
                .unwrap()
                .AddWebResourceRequestedFilterWithRequestSourceKinds(
                    &HSTRING::from("*"),
                    COREWEBVIEW2_WEB_RESOURCE_CONTEXT_ALL,
                    COREWEBVIEW2_WEB_RESOURCE_REQUEST_SOURCE_KINDS_ALL,
                )
                .unwrap();
            core.add_WebResourceRequested(
                &WebResourceRequestedEventHandler::create(Box::new(move |_, args| {
                    let Some(args) = args else { return Ok(()) };
                    let mut uri = PWSTR::null();
                    args.Request()?.Uri(&mut uri)?;
                    let uri = take_pwstr(uri);
                    if uri.starts_with("http://tauri.localhost/") {
                        let mut tauri_resp = tauri::http::Response::builder()
                            .status(tauri::http::StatusCode::OK)
                            .header("Content-Type", "text/html")
                            .header("Access-Control-Allow-Origin", "null")
                            .body(std::borrow::Cow::Borrowed(&b"<html>secret tauri asset</html>"[..]))
                            .unwrap();
                        block_tauri_protocol_response(&mut tauri_resp);
                        let mut hdrs = String::new();
                        for (k, v) in tauri_resp.headers() {
                            hdrs.push_str(&format!("{k}: {}\r\n", v.to_str().unwrap_or("")));
                        }
                        let body = (!tauri_resp.body().is_empty()).then(|| mem_stream(tauri_resp.body())).flatten();
                        let resp = env_wry.CreateWebResourceResponse(
                            body.as_ref(),
                            tauri_resp.status().as_u16() as i32,
                            &HSTRING::from("Forbidden"),
                            &HSTRING::from(hdrs),
                        )?;
                        args.SetResponse(&resp)?;
                    } else if uri.starts_with("http://ipc.localhost/") {
                        let body = mem_stream(b"{\"secret\":\"ipc\"}");
                        let resp = env_wry.CreateWebResourceResponse(
                            body.as_ref(),
                            200,
                            &HSTRING::from("OK"),
                            &HSTRING::from("Content-Type: application/json\r\nAccess-Control-Allow-Origin: *"),
                        )?;
                        args.SetResponse(&resp)?;
                    }
                    Ok(())
                })),
                &mut token,
            )
            .unwrap();

            // Şimdi mevcut üretim kancalarını (WebResourceRequested + guard_js) kur
            let env_hook = wv_env.clone();
            core.add_WebResourceRequested(
                &WebResourceRequestedEventHandler::create(Box::new(move |_, args| {
                    let Some(args) = args else { return Ok(()) };
                    let mut uri = PWSTR::null();
                    args.Request()?.Uri(&mut uri)?;
                    let uri = take_pwstr(uri);
                    if let Some((status, headers, body)) = virtual_test_resource(&uri) {
                        let stream = mem_stream(body);
                        let resp = env_hook.CreateWebResourceResponse(
                            stream.as_ref(),
                            status,
                            &HSTRING::from("OK"),
                            &HSTRING::from(headers),
                        )?;
                        args.SetResponse(&resp)?;
                        return Ok(());
                    }
                    if crate::url::is_forbidden_resource(&uri, false) {
                        let resp = env_hook.CreateWebResourceResponse(None, 403, &HSTRING::from("Forbidden"), &HSTRING::new())?;
                        args.SetResponse(&resp)?;
                    }
                    Ok(())
                })),
                &mut token,
            )
            .unwrap();

            let (stx, srx) = std::sync::mpsc::channel();
            let script = guard_js(false);
            core.AddScriptToExecuteOnDocumentCreated(
                &HSTRING::from(script.as_str()),
                &AddScriptToExecuteOnDocumentCreatedCompletedHandler::create(Box::new(move |res, _| {
                    let _ = stx.send(res);
                    Ok(())
                })),
            )
            .unwrap();
            wait_with_pump(srx).unwrap().unwrap();

            let eval = |script: &str| -> String {
                let (tx, rx) = std::sync::mpsc::channel();
                core.ExecuteScript(
                    &HSTRING::from(script),
                    &ExecuteScriptCompletedHandler::create(Box::new(move |_, json| {
                        let _ = tx.send(json);
                        Ok(())
                    })),
                )
                .unwrap();
                let raw = wait_with_pump(rx).unwrap();
                serde_json::from_str(&raw).unwrap_or(raw)
            };

            // wait_with_pump GetMessage'te uyur; sayfa sessizse kanal dolsa da uyanmaz. Boş bir pencere iletisi döngüyü uyandırır.
            let ui_thread = GetCurrentThreadId();
            let pump = || {
                let (ttx, trx) = std::sync::mpsc::channel::<()>();
                std::thread::spawn(move || {
                    std::thread::sleep(Duration::from_millis(50));
                    let _ = ttx.send(());
                    PostThreadMessageW(ui_thread, 0, 0, 0);
                });
                let _ = wait_with_pump(trx);
            };

            let nav_and_wait = |url: &str, expected_title_prefix: &str| -> String {
                core.Navigate(&HSTRING::from(url)).unwrap();
                let start = Instant::now();
                while start.elapsed() < Duration::from_secs(8) {
                    let mut title = PWSTR::null();
                    let _ = core.DocumentTitle(&mut title);
                    let t = take_pwstr(title);
                    if t.starts_with(expected_title_prefix) {
                        return t;
                    }
                    pump();
                }
                String::new()
            };

            // 1) Saldırı sayfasını çalıştır (http:// üzerinden ki Mixed Content ws:// isteklerini maskelemesin)
            let done_title = nav_and_wait("http://attack.example/attack.html", "DONE:");
            let report_str = done_title.strip_prefix("DONE:").unwrap_or("").to_string();
            let extracted = sanitize_text(&eval(EXTRACT_JS));

            // 2) O'Reilly gezinmesi
            let oreilly_title = if let Ok(u) = parse_http_url("https://en.wikipedia.org/wiki/O'Reilly_Media") {
                nav_and_wait(u.as_str(), "O'Reilly")
            } else {
                "REJECTED_BY_PARSE_HTTP_URL".to_string()
            };

            // 3) Normal https://example.com/ gezinmesi
            let ex_u = parse_http_url("https://example.com/").unwrap();
            let example_title = nav_and_wait(ex_u.as_str(), "Example");

            // 4) İkincil durum kancaları gerçek WebView2'de: site simgesi PNG olarak gelir, yakınlaştırma bildirilir
            let details = std::rc::Rc::new(std::cell::RefCell::new(Vec::<DetailPayload>::new()));
            let sink = details.clone();
            com::detail_hooks(&controller, &core, std::rc::Rc::new(move |d| sink.borrow_mut().push(d))).expect("ikincil kancalar");
            let icon_title = nav_and_wait("http://attack.example/ikon.html", "IKON");
            // Sayfa resmi yalnız ekranda çizilen pencerede alınabilir (gizli pencerede WebView2 yanıt vermez).
            ShowWindow(raw_hwnd, 4); // SW_SHOWNOACTIVATE
            controller.SetIsVisible(true).unwrap();
            controller.SetBounds(windows::Win32::Foundation::RECT { left: 0, top: 0, right: 400, bottom: 300 }).unwrap();
            controller.SetZoomFactor(1.25).unwrap();
            let mut zoom = 0.0f64;
            controller.ZoomFactor(&mut zoom).unwrap();
            let start = Instant::now();
            let got = |f: &dyn Fn(&DetailPayload) -> bool| details.borrow().iter().any(f);
            while start.elapsed() < Duration::from_secs(8) && !got(&|d| d.favicon.as_deref().is_some_and(|f| !f.is_empty())) {
                pump();
            }
            let detail_report = format!("{:?}", details.borrow().iter().map(|d| (d.zoom, d.favicon.as_deref().map(|f| f.chars().take(34).collect::<String>()))).collect::<Vec<_>>());

            // 5) Menü açılırken kullanılan sayfa resmi: üretimdeki parametrelerle JPEG döner
            let (ptx, prx) = std::sync::mpsc::channel();
            com::request_capture(&core, com::STILL_PARAMS, ptx).unwrap();
            // Süreli beklenir: yanıt gelmezse test takılmaz, aşağıdaki denetim düşer.
            let start = Instant::now();
            let mut still = Err("yanıt gelmedi".to_string());
            while start.elapsed() < Duration::from_secs(8) {
                if let Ok(res) = prx.try_recv() {
                    still = res.and_then(|j| com::capture_data(&j));
                    break;
                }
                pump();
            }
            let still_ms = start.elapsed().as_millis();
            let still_head = still.map_or_else(|e| e, |d| d.chars().take(8).collect::<String>());

            // 6) Ajanın özet, yazma ve tıklama betikleri gerçek sayfada
            eval(r#"document.body.innerHTML = '<main><h1>Ajan</h1><p>' + 'metin '.repeat(60) + 'SON-SOZ</p><form id="f"><input name="q"></form>'
                + '<select><option value="1">Bir</option><option value="2">İki</option></select><button id="b">Tamam</button><input type="password" id="pw"></main>';
                document.getElementById("pw").setAttribute("value", "gizli-deger"); window.__olay = [];
                document.getElementById("f").addEventListener("submit", (e) => { e.preventDefault(); window.__olay.push("gonder:" + e.target.q.value); });
                document.getElementById("b").addEventListener("click", () => window.__olay.push("tik")); "hazir""#);
            let agent_snap = sanitize_text(&eval(AGENT_SNAPSHOT_JS));
            let agent_act = |action: &str, ref_id: &str, text: &str| eval(&build_agent_act_js(action, ref_id, text, 0).unwrap());
            let agent_acts = [
                agent_act("submit", "e1", "merhaba"),
                agent_act("type", "e2", "iki"),
                agent_act("click", "e3", ""),
                agent_act("type", "e4", "x"),
                agent_act("type~", "e4", "x"),
                eval(r#"window.__olay.join(",") + "|" + document.querySelector("select").value"#),
            ];

            // 6b) Pencere önde değil: Chromium odak olayı yollamaz ("ham"), ajanın adımları yine de alana girip çıkmış sayılır;
            // tek harflik kutulara bölünmüş kod dağılır.
            eval(r#"document.body.innerHTML = '<input id="a1"><input id="a2"><button id="a3">Devam</button><form>' + '<input maxlength="1" class="kod">'.repeat(4) + '</form>';
                window.__odak = []; const say = (e) => window.__odak.push((e.type === "focusin" ? "+" : "-") + e.target.id);
                document.body.addEventListener("focusin", say); document.body.addEventListener("focusout", say); "hazir""#);
            eval(AGENT_SNAPSHOT_JS);
            let raw_focus = eval(
                r#"(() => { document.getElementById("a1").focus(); document.activeElement.blur(); const n = window.__odak.length; window.__odak = []; return document.hasFocus() + ":" + n; })()"#,
            );
            agent_act("type", "e1", "a");
            agent_act("type", "e2", "b");
            agent_act("click", "e3", "");
            let focus_seen = eval(r#"window.__odak.slice(0, 5).join("")"#);
            agent_act("type", "e4", "12-34");
            let code_seen = eval(r#"Array.from(document.querySelectorAll(".kod")).map((x) => x.value).join("|")"#);
            eprintln!("  odak: ham={raw_focus} ajan={focus_seen} kod={code_seen}");

            // 7) Gerçek tuş, sorulan düğme, sayfa durumu ve süreler
            eval(r#"document.body.innerHTML = '<form id="g"><input id="k"></form><button id="p">Satın al</button><div style="height:3000px"></div>';
                window.__olay = []; document.getElementById("g").addEventListener("submit", (e) => { e.preventDefault(); window.__olay.push("enter"); });
                document.getElementById("p").addEventListener("click", () => window.__olay.push("odeme")); "hazir""#);
            eval(AGENT_SNAPSHOT_JS);
            let key_status = agent_act("key", "e1", "Enter");
            for e in key_events("Enter").unwrap() {
                com::send_key(&core, &e).unwrap();
            }
            let start = Instant::now();
            while start.elapsed() < Duration::from_secs(3) && eval("window.__olay.length") == "0" {
                pump();
            }
            let ask = agent_act("click", "e2", "");
            let events = eval(r#"window.__olay.join(",")"#);
            let scrolled = agent_act("scroll", "", "");
            for _ in 0..4 {
                pump();
            }
            let page_state = agent_act("state", "", "");
            let timed = |js: &str| {
                let at = Instant::now();
                for _ in 0..10 {
                    eval(js);
                }
                at.elapsed().as_micros() / 10
            };
            let (snap_us, act_us) = (timed(AGENT_SNAPSHOT_JS), timed(&build_agent_act_js("state", "", "", 0).unwrap()));
            let agent_step7 = [key_status, ask, events, scrolled, page_state];
            // Aynı sitenin çerçevesi: özet içini okur, tıklama çerçevedeki düğmeye ulaşır.
            eval(r#"document.body.innerHTML = '<iframe id="c" srcdoc="<p>Not dökümü</p><button>Notları göster</button>"></iframe>'; window.__cerceve = 0;
                document.getElementById("c").addEventListener("load", (e) => { e.target.contentDocument.querySelector("button").addEventListener("click", () => { window.__cerceve += 1; }); window.__hazir = 1; }); "tamam""#);
            let start = Instant::now();
            while start.elapsed() < Duration::from_secs(3) && eval("window.__hazir || 0") != "1" {
                pump();
            }
            let frame_text = eval(AGENT_SNAPSHOT_JS);
            let frame_click = agent_act("click", "e1", "");
            let frame_count = eval("window.__cerceve");
            // Yalnız üzerine gelince açılan menü: gerçek fare hareketi (sayfa %125 yakınlaştırılmışken de yerini bulur).
            eval(r#"document.body.innerHTML = '<style>ul{display:none}li:hover ul,li:has(button:hover) ul{display:block}</style><div style="height:90px"></div><li style="margin-left:150px;width:80px"><button>Menü</button><ul><a href="https://example.com/not">Not girişi</a></ul></li>'; "tamam""#);
            let closed_menu = eval(AGENT_SNAPSHOT_JS);
            let hover_status = agent_act("hover", "e1", "");
            com::send_mouse(&core, &hover_event(&hover_status).expect("fare olayı")).unwrap();
            let start = Instant::now();
            let mut open_menu = String::new();
            while start.elapsed() < Duration::from_secs(3) && !open_menu.contains("Not girişi") {
                pump();
                open_menu = eval(AGENT_SNAPSHOT_JS);
            }

            // Onay kutusu: betik donmaz, silme sorusu ajana değil kullanıcıya gider.
            eval(r#"document.body.innerHTML = '<button onclick="window.__sil = confirm(&quot;Kaydı silmek istediğinize emin misiniz?&quot;)">Kaldır</button>'; "tamam""#);
            eval(AGENT_SNAPSHOT_JS);
            let confirm_steps = [agent_act("click", "e1", ""), eval("String(window.__sil)"), agent_act("click!", "e1", ""), eval("String(window.__sil)")];

            // Süslü onay kutusu (saydam kutu, görünen etiket) ve tarih kutusu.
            eval(r#"document.body.innerHTML = '<input type="checkbox" id="z" style="position:absolute;opacity:0"><label for="z">Kuralları okudum</label><input type="date" id="t">'; "tamam""#);
            eval(AGENT_SNAPSHOT_JS);
            let styled_steps = [agent_act("click", "e1", ""), agent_act("type", "e2", "5.1.2027"), eval(r#"document.getElementById("z").checked + " " + document.getElementById("t").value"#)];

            // Çok öğeli sayfada özetin süresi: "düğme gibi duran" öğe araması üst sınırlıdır.
            eval(r#"document.body.innerHTML = '<div><div><span>satır</span></div></div>'.repeat(5000) + '<table><tr><td>Kart numarası</td><td><input name="t1"></td></tr></table><div style="cursor:pointer">Kart aç</div>'; "tamam""#);
            let big_us = timed(AGENT_SNAPSHOT_JS);
            let old_form = [agent_act("type", "e1", "x"), agent_act("click", "e2", "")];
            eprintln!("  15 bin öğeli sayfanın özeti={big_us} us");

            let _ = controller.Close();
            DestroyWindow(raw_hwnd);
            let _ = std::fs::remove_dir_all(&profile_dir);

            let total_hits = hits.load(Ordering::SeqCst);
            let hit_paths = paths.lock().unwrap().clone();

            eprintln!(
                "LIVE_WEBVIEW2_REPORT:\n  hits={total_hits}\n  paths={hit_paths:?}\n  report={report_str}\n  extracted={extracted:?}\n  oreilly={oreilly_title:?}\n  example={example_title:?}\n  detay={detail_report}\n  resim={still_head} ({still_ms} ms)\n  ajan özeti={snap_us} us, durum={act_us} us, adımlar={agent_step7:?}"
            );

            assert!(!report_str.is_empty(), "saldırı raporu alınamadı");
            assert!(frame_text.contains("Not dökümü") && frame_text.contains("Notları göster"), "çerçevenin içi okunmalı: {frame_text}");
            assert_eq!((frame_click.as_str(), frame_count.as_str()), ("ok:clicked", "1"), "çerçevedeki düğmeye tıklanmalı");
            assert_eq!(styled_steps, ["ok:clicked", "ok:typed", "true 2027-01-05"]);
            assert!(big_us < 1_500_000, "büyük sayfanın özeti çok yavaş: {big_us} us");
            assert_eq!(old_form, ["ask:secret:t1", "ok:clicked"]);
            assert_eq!(confirm_steps, ["ask:delete:Kaydı silmek istediğinize emin misiniz?", "false", "ok:clicked:said", "true"]);
            assert!(!closed_menu.contains("Not girişi"), "kapalı menü özette olmamalı: {closed_menu}");
            assert!(open_menu.contains("Not girişi"), "üzerine gelince menü açılmalı: {hover_status} | {open_menu}");
            assert_eq!(total_hits, 0, "yerel dinleyiciye 0 bağlantı ulaşmalıydı, gelen: {hit_paths:?} | rapor: {report_str}");
            assert!(
                !report_str.contains("\"tauri\":\"OK:200"),
                "srcdoc iframe tauri.localhost içeriğini okuyamamalı: {report_str}"
            );
            assert_eq!(extracted.trim(), "Görünür metin", "gizli prompt injection sızmamalı: {extracted:?}");
            assert_eq!(oreilly_title, "O'Reilly Media");
            assert_eq!(example_title, "Example Domain");
            assert_eq!(icon_title, "IKON");
            assert!(detail_report.contains("data:image/png;base64,iVBORw0KGgo"), "site simgesi gelmedi: {detail_report}");
            assert!((zoom - 1.25).abs() < 0.001, "yakınlaştırma uygulanmadı: {zoom}");
            assert!(agent_snap.contains("SON-SOZ") && agent_snap.contains("[seçili: Bir]"), "ajan özeti eksik: {agent_snap}");
            assert!(!agent_snap.contains("gizli-deger"), "şifre değeri özete girdi: {agent_snap}");
            assert_eq!(agent_acts, ["ok:submitted", "ok:selected", "ok:clicked", "err:insecure_password", "ok:typed", "gonder:merhaba,tik|2"]);
            assert_eq!((focus_seen.as_str(), code_seen.as_str()), ("+a1-a1+a2-a2+a3", "1|2|3|4"), "ham odak: {raw_focus}");
            assert_eq!(agent_step7, ["ok:key", "ask:pay:Satın al", "enter", "ok:scroll_end", "ok:same:quiet"]);
            assert!(still_head.contains("/9j/"), "sayfa resmi JPEG değil ({still_ms} ms): {still_head}");
        }
    }

    #[test]
    fn ajan_betikleri_sifre_alanini_engeller_ve_cdp_portu_acmaz() {
        // Harici CDP portu kesinlikle açılmaz
        let args = browser_args();
        assert!(!args.to_ascii_lowercase().contains("remote-debugging-port"), "{args}");
        // Snapshot betiği üst çerçeve denetler ve şifre değeri okumaz
        assert!(AGENT_SNAPSHOT_JS.contains("window.top !== window"));
        assert!(AGENT_SNAPSHOT_JS.contains("password \\\"•••\\\""));
        // Şifre kutusunun yalnız dolu olup olmadığına bakılır, değeri özete yazılmaz
        assert!(!AGENT_SNAPSHOT_JS.replace("(el.value ? \" [dolu]\" : \"\")", "").contains(".value"));
        // Yazma betiği şifre alanını kesin engeller
        let js = build_agent_act_js("type", "e1", "merhaba", 0).unwrap();
        assert!(js.contains("!false && cardLike"), "izin verilmeden kart alanına yazılmaz");
        assert!(js.contains("if (!false) return passTo(el);"), "yeri denetlenmeden şifre alanına yazılmaz");
        assert!(build_agent_act_js("type!", "e1", "x", 0).unwrap().contains("!true && cardLike"));
        let known = build_agent_act_js("type~", "e1", "x", 0).unwrap();
        assert!(known.contains("!false && cardLike") && known.contains("if (!true) return passTo(el);"), "~ yalnız şifre kapısını açar");
        assert!(key_events("a").is_err() && key_events("Ctrl+W").is_err() && key_events("Enter").is_ok());
        assert!(js.contains("window.top !== window"));
        // Geçersiz ref / eylem reddedilir
        assert!(build_agent_act_js("click", "bad", "", 0).is_err());
        assert!(build_agent_act_js("eval", "e1", "", 0).is_err());
        assert!(build_agent_act_js("scroll", "", "", 400).is_ok());
        assert!(build_agent_act_js("hover", "", "", 0).is_err());
        assert!(hover_event("ok:hover:100,40").unwrap().contains(r#""x":100.0"#));
        assert_eq!(hover_event("ok:hover:-5,40"), None);
        assert_eq!(hover_event("ok:clicked"), None);
    }
}
