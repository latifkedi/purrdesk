//! Dış bağlantı doğrulayıcısı (P14b, §4.8; P48 G3/G4): yalnız genel ağdaki http/https adreslerine izin verir.
use std::net::IpAddr;

use tauri::Url;

/// Eski sabit daemon portu (geriye uyum: hep reddedilir); çalışma anındaki gerçek port (kullanıcı başına, daemon.json)
/// ve ayardaki tercih edilen port da ayrıca reddedilir (G4).
pub(crate) const DAEMON_PORT: u16 = 8770;

/// Herhangi bir adı yerel/özel IP'ye çözen joker DNS hizmetleri (DNS rebinding kolaylığı); tümü reddedilir.
pub(crate) const REBIND_SUFFIXES: &[&str] = &[
    "nip.io",
    "sslip.io",
    "xip.io",
    "localtest.me",
    "lvh.me",
    "traefik.me",
    "localhost.run",
];

const SHELL_URL_MAX: usize = 2048;
const NAV_URL_MAX: usize = 16_384;

/// Bağlı daemon'un gerçek portu; henüz bağlanılmadıysa ayardaki tercih, o da yoksa eski sabit port.
pub(crate) fn daemon_port() -> u16 {
    crate::daemon::current_port()
        .or_else(|| crate::daemon::env().ok().and_then(|e| e.port))
        .unwrap_or(DAEMON_PORT)
}

fn is_daemon_port(port: Option<u16>) -> bool {
    let pref = crate::daemon::env().ok().and_then(|e| e.port);
    port.is_some_and(|p| p == DAEMON_PORT || p == daemon_port() || Some(p) == pref)
}

fn is_blocked_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v4) => {
            let o = v4.octets();
            v4.is_loopback() // 127.0.0.0/8
                || v4.is_private() // 10/8, 172.16/12, 192.168/16
                || v4.is_link_local() // 169.254/16
                || o[0] == 0 // 0.0.0.0/8 "bu ağ"
                || v4.is_broadcast()
                || v4.is_multicast() // 224.0.0.0/4 (mDNS, SSDP)
                || o[0] >= 240 // 240.0.0.0/4 ayrılmış
                || (o[0] == 198 && (o[1] & 0xfe) == 18) // 198.18.0.0/15 kıyaslama
                || (o[0] == 100 && (o[1] & 0xC0) == 64) // 100.64.0.0/10 CGNAT
        }
        IpAddr::V6(v6) => {
            if let Some(v4) = v6.to_ipv4_mapped() {
                return is_blocked_ip(IpAddr::V4(v4));
            }
            if v6.to_ipv4().is_some_and(|v4| v4.octets()[..3] == [0, 0, 0] || is_blocked_ip(IpAddr::V4(v4))) {
                return true; // ::a.b.c.d (IPv4 uyumlu)
            }
            let s = v6.segments();
            v6.is_loopback() // ::1
                || v6.is_unspecified() // ::
                || v6.is_multicast() // ff00::/8
                || (s[..4] == [0, 0, 0, 0] && s[4] == 0xffff && s[5] == 0) // ::ffff:0:0:0/96 SIIT (RFC 2765)
                || (s[0] == 0x0064 && s[1] == 0xff9b) // 64:ff9b::/96 NAT64 (gömülü IPv4)
                || (s[0] & 0xfe00) == 0xfc00 // fc00::/7 unique local
                || (s[0] & 0xffc0) == 0xfe80 // fe80::/10 link-local
                || (s[0] & 0xffc0) == 0xfec0 // fec0::/10 site-local (eskimiş)
        }
    }
}

fn is_blocked_host(host: &str) -> bool {
    let h = host.trim_end_matches('.').to_ascii_lowercase();
    if h.is_empty() || h == "localhost" || h.ends_with(".localhost") || h.ends_with(".local") {
        return true;
    }
    if REBIND_SUFFIXES.iter().any(|d| h == *d || h.ends_with(&format!(".{d}"))) {
        return true;
    }
    // Yüzde kodlu (%25eth0 bölge kimliği, %31 vb.) ve ASCII dışı (tam genişlikli rakam/nokta) sunucular reddedilir.
    if !h.is_ascii() || h.contains('%') {
        return true;
    }
    let bare = h.strip_prefix('[').and_then(|s| s.strip_suffix(']')).unwrap_or(&h);
    if let Ok(ip) = bare.parse::<IpAddr>() {
        return is_blocked_ip(ip);
    }
    // Oktal/onaltılık/tek tam sayı IPv4 gösterimlerini (0x7f000001, 2130706433, 127.1 vb.) engelle:
    // gerçek bir alan adının son etiketi tümüyle rakam ya da 0x önekli olamaz.
    let last = bare.rsplit('.').next().unwrap_or("");
    !last.is_empty() && (last.chars().all(|c| c.is_ascii_digit()) || last.starts_with("0x"))
}

/// Yalnız genel ağdaki http:// ve https:// şemalarını kabul eder; javascript:, file:, data:,
/// boşluk/tırnak karakterleri ve loopback/özel/link-local adresler reddedilir (open_url / rundll32 kapısı).
pub fn validate_http_url(url: &str) -> Result<&str, String> {
    let u = precheck(url, true, true)?;
    parse_http_url(u)?;
    Ok(u)
}

/// `validate_http_url` + WHATWG ayrıştırması (Chromium ile aynı kurallar): 0x7f000001, 2130706433,
/// 127.1, yüzde kodlu ve tam genişlikli sunucular 127.0.0.1'e, IDN (türkiye) xn--'e çevrilip yeniden
/// denetlenir; userinfo ve 8770 portu reddedilir. Dönen adres tarayıcıya verilecek kanonik biçimdir.
/// Dahili tarayıcı gezinmelerinde RFC 3986 tek tırnak (`'`) ve 16384 bayta kadar adresler kabul edilir (ORTA-2).
pub fn parse_http_url(url: &str) -> Result<Url, String> {
    let raw = precheck(url, false, false)?;
    let parsed = Url::parse(raw).map_err(|_| "geçersiz adres".to_string())?;
    precheck(parsed.as_str(), true, false)?;
    if !matches!(parsed.scheme(), "http" | "https") || !parsed.username().is_empty() || parsed.password().is_some() {
        return Err("geçersiz adres".into());
    }
    if is_daemon_port(parsed.port()) {
        return Err("yerel veya özel ağ adreslerine izin verilmez".into());
    }
    match parsed.host_str() {
        Some(h) if !is_blocked_host(h) => Ok(parsed),
        _ => Err("yerel veya özel ağ adreslerine izin verilmez".into()),
    }
}

/// Bu bilgisayardaki geliştirme sayfası (Cebrail kararı, 30.12.2026): yalnız `localhost`, `127.0.0.1` ve `[::1]`; başka
/// yerel ağ adresi, userinfo ve Purrdesk'in kendi servisinin portu (hangi adla yazılırsa yazılsın) reddedilir.
pub fn parse_local_url(url: &str) -> Result<Url, String> {
    let parsed = Url::parse(precheck(url, false, false)?).map_err(|_| "geçersiz adres".to_string())?;
    if !matches!(parsed.scheme(), "http" | "https") || !is_local_page(&parsed) {
        return Err("yerel veya özel ağ adreslerine izin verilmez".into());
    }
    Ok(parsed)
}

fn is_local_page(u: &Url) -> bool {
    u.username().is_empty()
        && u.password().is_none()
        && !is_daemon_port(u.port_or_known_default())
        && matches!(u.host_str(), Some("localhost" | "127.0.0.1" | "[::1]"))
}

/// Sekmenin türüne göre adres kapısı: yerel sekme yalnız yerel sayfada, genel sekme yalnız genel ağda gezinir.
pub fn parse_page_url(url: &str, local: bool) -> Result<Url, String> {
    if local { parse_local_url(url) } else { parse_http_url(url) }
}

/// Ham metin kapısı: ayrıştırıcı esnekliğine (eksik eğik çizgi, ters eğik çizgi, userinfo) güvenmeden reddeder.
fn precheck(url: &str, check_host: bool, strict_shell: bool) -> Result<&str, String> {
    let u = url.trim();
    let max_len = if strict_shell { SHELL_URL_MAX } else { NAV_URL_MAX };
    if u.is_empty()
        || u.len() > max_len
        || u.chars().any(|c| {
            c.is_whitespace() || c.is_control() || matches!(c, '"' | '`') || (strict_shell && c == '\'')
        })
    {
        return Err("geçersiz adres".into());
    }
    // `get` char sınırında panik etmez (çok baytlı karakterli girdiler için).
    let rest = if u.get(..8).is_some_and(|h| h.eq_ignore_ascii_case("https://")) {
        &u[8..]
    } else if u.get(..7).is_some_and(|h| h.eq_ignore_ascii_case("http://")) {
        &u[7..]
    } else {
        return Err("yalnız http(s) adreslerine izin verilir".into());
    };
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    if authority.is_empty() || authority.starts_with('.') || authority.contains('@') || authority.contains('\\') {
        return Err("geçersiz adres sunucusu".into());
    }
    let host = if let Some(after_bracket) = authority.strip_prefix('[') {
        let Some((ipv6, rem)) = after_bracket.split_once(']') else {
            return Err("geçersiz adres sunucusu".into());
        };
        if !rem.is_empty() && !rem.starts_with(':') {
            return Err("geçersiz adres sunucusu".into());
        }
        &authority[..=ipv6.len() + 1]
    } else {
        authority.split(':').next().unwrap_or("")
    };
    if host.is_empty() || (check_host && is_blocked_host(host)) {
        return Err("yerel veya özel ağ adreslerine izin verilmez".into());
    }
    Ok(u)
}

/// Alt kaynak istekleri için (WebResourceRequested, tüm istekler): fail-closed. Yalnız http/https/ws/wss
/// (genel sunucu, userinfo yok, daemon portu değil) ile sunucusuz data:/blob: geçer; ayrıştırılamayan reddedilir.
/// `local`: istek yerel sekmeden geliyor; o sekme kendi geliştirme sunucusuna da ulaşabilir (Purrdesk servisine değil).
pub fn is_forbidden_resource(uri: &str, local: bool) -> bool {
    let Ok(u) = Url::parse(uri) else { return true };
    if local && matches!(u.scheme(), "http" | "https" | "ws" | "wss") && is_local_page(&u) {
        return false;
    }
    match u.scheme() {
        "data" | "blob" => false,
        "http" | "https" | "ws" | "wss" => {
            !u.username().is_empty()
                || u.password().is_some()
                || is_daemon_port(u.port_or_known_default())
                || u.host_str().is_none_or(is_blocked_host)
        }
        _ => true,
    }
}

/// Gezinme kancaları için: dahili boş sayfa (ve iframe srcdoc) dışında yalnız `parse_http_url` geçenler.
pub fn is_allowed_navigation(url: &str, local: bool) -> bool {
    matches!(url, "about:blank" | "about:srcdoc") || parse_page_url(url, local).is_ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn http_ve_https_adresleri_kabul_edilir() {
        assert_eq!(
            validate_http_url("https://sahtekisi.github.io/ahbar/1"),
            Ok("https://sahtekisi.github.io/ahbar/1")
        );
        assert_eq!(
            validate_http_url("  http://example.com/haber?id=42#top  "),
            Ok("http://example.com/haber?id=42#top")
        );
        assert_eq!(
            validate_http_url("HTTPS://EXAMPLE.COM:8080/path"),
            Ok("HTTPS://EXAMPLE.COM:8080/path")
        );
    }

    #[test]
    fn tehlikeli_ve_gecersiz_semalar_reddedilir() {
        for bad in [
            "",
            "   ",
            "javascript:alert(1)",
            "JAVASCRIPT:alert(1)",
            "file:///C:/Windows/System32/calc.exe",
            "FILE://localhost/c$/Windows/win.ini",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
            "mailto:user@example.com",
            "ftp://example.com/file",
            "//example.com/protokolsuz",
            "/yerel/yol",
            "https://",
            "http:///bos-sunucu",
            "https://.nokta.com",
            "https://kullanici:sifre@example.com/",
            "https://example.com\\ters-egik",
            "https://:8080/portsuz-sunucu",
            "aaaaaaaé",
            "aaaaaaé",
            "ğğğğğğ",
            "https://example.com/bosluk var",
            "https://example.com/satir\nsonu",
            "https://example.com/null\0karakter",
            "https://example.com/\"tirnak\"",
            "https://example.com/'tek-tirnak'",
            "https://example.com/`backtick`",
            "http://localhost/admin",
            "http://LOCALHOST:8770/health",
            "http://sub.localhost/test",
            "http://cihaz.local/api",
            "http://127.0.0.1/",
            "http://127.0.0.1:8770/hook/claude",
            "http://127.255.255.254/",
            "http://[::1]/",
            "http://[::1]:8770/",
            "http://[0:0:0:0:0:0:0:1]/",
            "http://[::ffff:127.0.0.1]/",
            "http://[::ffff:192.168.1.1]/",
            "http://10.0.0.1/",
            "http://10.255.255.255:8080/",
            "http://172.16.0.1/",
            "http://172.31.255.255/",
            "http://192.168.0.1/",
            "http://192.168.1.254:9000/",
            "http://169.254.169.254/latest/meta-data/",
            "http://0.0.0.0/",
            "http://[fe80::1]/",
            "http://[fc00::1]/",
            "http://[fd12:3456:789a::1]:8080/",
            "http://2130706433/",
            "http://0x7f000001/",
            "http://127.1/",
            "http://0177.0.0.1/",
            "http://0x7f.1/",
            "http://localhost./",
            "http://[fe80::1%25eth0]/",
            "http://[fe80::1%eth0]/",
            "http://[::127.0.0.1]/",
            "http://127%2e0.0.1/",
            "http://１２７.0.0.1/",
        ] {
            assert!(validate_http_url(bad).is_err(), "reddedilmeliydi: {bad:?}");
        }
        assert!(validate_http_url("https://172.15.0.1/").is_ok());
        assert!(validate_http_url("https://172.32.0.1/").is_ok());
        assert!(validate_http_url("https://bad.cafe/").is_ok());
        assert!(validate_http_url("https://[2606:4700::1111]/").is_ok());
    }

    /// §6.3-1: şartname tablosu + kodlama/IDN atlatma biçimleri; hepsi hem ham kapıda hem ayrıştırmada reddedilir.
    #[test]
    fn rejects_forbidden_schemes_and_private_ips() {
        for bad in [
            "file:///C:/Windows/win.ini",
            "file://1.2.3.4/paylasim",
            "javascript:alert(1)",
            "data:text/html,x",
            "blob:https://a",
            "tauri://localhost",
            "http://tauri.localhost",
            "http://ipc.localhost/daemon_info",
            "http://127.0.0.1:8770/health",
            "http://[::1]:8770",
            "http://169.254.169.254",
            "http://192.168.1.1",
            "ms-settings:about",
            "search-ms:query=x",
            "ms-appinstaller:?source=http://evil/a.msix",
            "mailto:a@b.c",
            "pcdurum:x",
            "vbscript:x",
            "view-source:https://example.com",
            "about:blank",
            "edge://settings",
            "chrome://version",
            "masa://x",
            "asset://localhost/x",
            "ws://example.com/",
            "http://0x7f000001/",
            "http://2130706433/",
            "http://127.1/",
            "http://0177.0.0.1/",
            "http://127.0.0.1./",
            "http://[::ffff:127.0.0.1]/",
            "http://[::ffff:7f00:1]/",
            "http://[::ffff:a9fe:a9fe]/",
            "http://localhost./",
            "http://LOCALHOST/",
            "http://LocalHost.:80/",
            "http://ｌｏｃａｌｈｏｓｔ/",
            "http://xn--nxasmq6b.localhost/",
            "http://xn--kxae4bafwg.local/",
            "http://user@example.com/",
            "http://user:pass@example.com/",
            "https://example.com@127.0.0.1/",
            "http:example.com",
            "http:/example.com",
            "http://example.com:8770/",
            "http://100.64.0.1/",
            "http://[fc00::1]/",
            "http://[fe80::1]/",
            "http://0.0.0.0/",
            "http://0/",
            "http://0.0.0.1/",
            "http://0.255.255.255/",
            "http://224.0.0.251/",
            "http://239.255.255.250:1900/",
            "http://255.255.255.255/",
            "http://240.0.0.1/",
            "http://198.18.0.1/",
            "http://[ff02::1]/",
            "http://[64:ff9b::a9fe:a9fe]/",
            "http://localtest.me:5173/",
            "http://127.0.0.1.nip.io:11434/",
            "http://10-0-0-1.sslip.io/",
            "http://LVH.ME/",
        ] {
            assert!(parse_http_url(bad).is_err(), "reddedilmeliydi: {bad:?}");
            assert!(!is_allowed_navigation(bad, false) || bad == "about:blank", "gezinme reddedilmeliydi: {bad:?}");
        }
        assert!(is_allowed_navigation("about:blank", false));
        for res in [
            "http://127.0.0.1:8770/health",
            "ws://127.0.0.1:8770/ws/control",
            "ws://[::1]/",
            "wss://localtest.me:5173/",
            "https://ipc.localhost/x",
            "http://ipc.localhost/daemon_info",
            "http://tauri.localhost/index.html",
            "http://10.1.2.3/a.png",
            "https://example.com:8770/",
            "http://x@169.254.169.254/latest/meta-data/",
            "http://x@192.168.1.1/admin/reset",
            "https://user:pw@example.com/a.js",
            "http://255.255.255.255/",
            "http://224.0.0.251/",
            "http://239.255.255.250:1900/",
            "http://0.0.0.1/",
            "http://[ff02::1]/",
            "http://[64:ff9b::7f00:1]/",
            "http://127.0.0.1.nip.io:11434/",
            "file:///C:/x",
            "ftp://example.com/",
            "chrome-extension://abc/x",
            "not a url",
            "",
        ] {
            assert!(is_forbidden_resource(res, false), "kaynak engellenmeliydi: {res}");
        }
        for res in ["https://cdn.example.com/a.js", "wss://example.com/s", "data:image/png;base64,AA", "blob:https://example.com/1", "http://198.17.0.1/"] {
            assert!(!is_forbidden_resource(res, false), "kaynak engellenmemeliydi: {res}");
        }
    }

    #[test]
    fn genel_adresler_kanonik_bicime_cevrilir() {
        assert_eq!(parse_http_url("HTTPS://EXAMPLE.COM:8080/a").unwrap().as_str(), "https://example.com:8080/a");
        assert_eq!(parse_http_url("https://xn--trkiye-3ya.gov.tr/").unwrap().host_str(), Some("xn--trkiye-3ya.gov.tr"));
        assert_eq!(parse_http_url("https://8.8.8.8/").unwrap().host_str(), Some("8.8.8.8"));
        assert!(parse_http_url("https://example.com/?q=1#x").is_ok());
        assert!(parse_http_url("https://[2606:4700::1111]/").is_ok());
        assert!(is_allowed_navigation("https://example.com/", false));
        // Unicode IDN adres çubuğundan gelebilir; xn-- biçimine çevrilir (open_url ise ASCII ister).
        assert_eq!(parse_http_url("https://türkiye.gov.tr/a").unwrap().host_str(), Some("xn--trkiye-3ya.gov.tr"));
        assert!(validate_http_url("https://türkiye.gov.tr/a").is_err());
    }

    #[test]
    fn orta2_single_quote_and_16k_allowed_in_navigation_but_rejected_in_open_url() {
        let oreilly = "https://en.wikipedia.org/wiki/O'Reilly_Media";
        let istanbul = "https://tr.wikipedia.org/wiki/İstanbul'un_Fethi";
        let long_ok = format!("https://example.com/?oauth={}", "a".repeat(4000));
        let max_ok = format!("https://example.com/?q={}", "a".repeat(16_384 - 23));
        let too_long = format!("https://example.com/?q={}", "a".repeat(16_385));

        assert!(parse_http_url(oreilly).is_ok(), "O'Reilly dahili gezinmede açılmalı");
        assert!(is_allowed_navigation(oreilly, false));
        assert!(parse_http_url(istanbul).is_ok(), "tek tırnaklı Türkçe Vikipedi açılmalı");
        assert!(parse_http_url(&long_ok).is_ok(), ">2048 bayt OAuth URL dahili gezinmede açılmalı");
        assert!(parse_http_url(&max_ok).is_ok(), "16384 bayt sınırında URL açılmalı");
        assert!(parse_http_url(&too_long).is_err(), ">16384 bayt URL reddedilmeli");

        // open_url (validate_http_url) kapısında sıkı kural (' yasak, <=2048 bayt) korunur.
        assert!(validate_http_url(oreilly).is_err(), "open_url tek tırnağı reddetmeli");
        assert!(validate_http_url(&long_ok).is_err(), "open_url >2048 baytı reddetmeli");
    }

    #[test]
    fn orta3_rejects_siit_ipv6_and_site_local_fec0() {
        for bad in [
            "http://[::ffff:0:127.0.0.1]/",
            "http://[::ffff:0:10.0.0.1]/",
            "http://[::ffff:0:192.168.1.1]/",
            "http://[::ffff:0:169.254.169.254]/",
            "http://[::ffff:0:8.8.8.8]/",
            "http://[fec0::1]/",
            "http://[feff::ffff]/",
        ] {
            assert!(parse_http_url(bad).is_err(), "SIIT/fec0 gezinmede reddedilmeli: {bad}");
            assert!(is_forbidden_resource(bad, false), "SIIT/fec0 alt kaynakta reddedilmeli: {bad}");
        }
    }

    #[test]
    fn yerel_sayfa_yalniz_kendi_sekmesinde_ve_servis_portu_haric() {
        for ok in ["http://localhost:5173/", "http://127.0.0.1:3000/a?b=1", "http://[::1]:8080/", "http://2130706433:5173/", "https://localhost/"] {
            assert!(parse_local_url(ok).is_ok(), "{ok}");
            assert!(parse_http_url(ok).is_err(), "genel sekmede reddedilmeli: {ok}");
            assert!(is_forbidden_resource(ok, false), "genel sayfadan ulaşılmamalı: {ok}");
            assert!(!is_forbidden_resource(ok, true), "{ok}");
        }
        let own = daemon_port();
        for bad in [
            "http://localhost:8770/".to_string(), "http://127.0.0.1:8770/".into(), "http://[::1]:8770/".into(), "http://0x7f000001:8770/".into(),
            format!("http://localhost:{own}/"), format!("ws://127.0.0.1:{own}/ws/control"),
            "http://192.168.1.1/".into(), "http://127.0.0.2:5173/".into(), "http://a.localhost:5173/".into(), "http://10.0.0.5/".into(),
            "http://a:b@localhost:5173/".into(), "file:///C:/x".into(), "http://nip.io/".into(),
        ] {
            assert!(parse_local_url(&bad).is_err(), "{bad}");
            assert!(is_forbidden_resource(&bad, true), "yerel sekmeden de yasak: {bad}");
        }
        assert!(!is_allowed_navigation("https://example.com/", true) && !is_allowed_navigation("http://localhost:5173/", false));
        assert!(!is_forbidden_resource("https://cdn.example.com/a.js", true));
    }
}
