//! Obsidian bağlantısı (W2-E, madde 20): yalnız `obsidian://open?vault=<ad>&file=<yol>` biçimi üretilir.
//! Arayüz keyfi şema/URL veremez; vault adı ve not yolu doğrulanır, yüzde-kodlanır. Obsidian yoksa anlaşılır hata.

/// Arayüzün ayırt ettiği hata kodu: Obsidian'ın `obsidian://` protokolü kayıtlı değil (kurulu değil).
pub(crate) const NOT_INSTALLED: &str = "OBSIDIAN_YOK";

const NAME_MAX: usize = 200;
const FILE_MAX: usize = 500;
/// Vault içinde yasak klasörler (AJAN-TALIMATI §5): Obsidian'dan bile açılmaz. W2 grup 2: her derinlikte
/// (daemon `card_rel_path` ile aynı kural; `özel` yazımı da `ozel` sayılır).
const DENIED_TOP: &[&str] = &["ozel", ".depolar"];

fn has_control(s: &str) -> bool {
    s.chars().any(char::is_control)
}

/// RFC 3986 "unreserved" dışındaki her bayt %XX olur (Türkçe harf, boşluk, `/`, `&`, `#`, `%` dahil).
pub(crate) fn percent_encode(s: &str) -> String {
    let mut out = String::with_capacity(s.len() * 3);
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'.' | b'_' | b'~' => out.push(b as char),
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}

fn validate_vault(vault: &str) -> Result<&str, String> {
    let v = vault.trim();
    if v.is_empty() || v.chars().count() > NAME_MAX || has_control(v) {
        return Err("Geçersiz vault adı".into());
    }
    if v == "." || v == ".." || v.contains(['/', '\\', ':']) {
        return Err("Vault adı klasör adı olmalı (yol değil)".into());
    }
    Ok(v)
}

fn validate_file(file: &str) -> Result<String, String> {
    let f = file.trim();
    if f.is_empty() || f.chars().count() > FILE_MAX || has_control(f) {
        return Err("Geçersiz not yolu".into());
    }
    if f.starts_with('/') || f.contains(['\\', ':']) {
        return Err("Not yolu vault köküne göreli olmalı".into());
    }
    let parts: Vec<&str> = f.split('/').collect();
    // Windows sondaki nokta/boşluğu atar: "ozel." diskte "ozel" klasörüdür (yasak klasöre dolaylı yol).
    if parts.iter().any(|p| p.is_empty() || *p == "." || *p == ".." || p.trim() != *p || p.ends_with('.')) {
        return Err("Geçersiz not yolu".into());
    }
    if parts.iter().any(|p| DENIED_TOP.contains(&p.to_lowercase().replace('ö', "o").as_str())) {
        return Err("Bu klasör Obsidian bağlantısıyla açılmaz".into());
    }
    Ok(f.to_string())
}

/// `obsidian://open?vault=…[&file=…]`; başka hiçbir biçim üretilmez.
pub(crate) fn build_uri(vault: &str, file: Option<&str>) -> Result<String, String> {
    let v = validate_vault(vault)?;
    let mut uri = format!("obsidian://open?vault={}", percent_encode(v));
    if let Some(f) = file.filter(|f| !f.trim().is_empty()) {
        uri.push_str("&file=");
        uri.push_str(&percent_encode(&validate_file(f)?));
    }
    Ok(uri)
}

/// Windows'ta `HKCR\obsidian` kayıtlıysa Obsidian kuruludur (protokol kaydı kurulumla gelir).
#[cfg(windows)]
pub(crate) fn is_installed() -> bool {
    use std::os::windows::process::CommandExt;
    std::process::Command::new("reg")
        .args(["query", r"HKCR\obsidian"])
        .creation_flags(0x0800_0000) // CREATE_NO_WINDOW
        .output()
        .is_ok_and(|o| o.status.success())
}

#[cfg(not(windows))]
pub(crate) fn is_installed() -> bool {
    false
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn turkce_ve_bosluklu_ad_kodlanir() {
        let u = build_uri("not kasasi", Some("projeler/Şef Masası/Masa.md")).unwrap();
        assert_eq!(u, "obsidian://open?vault=not%20kasasi&file=projeler%2F%C5%9Eef%20Masas%C4%B1%2FMasa.md");
    }

    #[test]
    fn ayirici_karakterler_enjekte_edemez() {
        let u = build_uri("v&x=1", Some("a/b#c%d?e")).unwrap();
        assert_eq!(u, "obsidian://open?vault=v%26x%3D1&file=a%2Fb%23c%25d%3Fe");
        assert_eq!(u.matches('&').count(), 1);
    }

    #[test]
    fn dosyasiz_yalniz_vault_acar() {
        assert_eq!(build_uri("Kasa", None).unwrap(), "obsidian://open?vault=Kasa");
        assert_eq!(build_uri("Kasa", Some("  ")).unwrap(), "obsidian://open?vault=Kasa");
    }

    #[test]
    fn gecersiz_vault_reddedilir() {
        for v in ["", "  ", ".", "..", "a/b", "a\\b", "C:", "a\nb", &"x".repeat(201)] {
            assert!(build_uri(v, None).is_err(), "{v:?}");
        }
    }

    #[test]
    fn gecersiz_yol_reddedilir() {
        for f in [
            "../x", "a/../b", "/mutlak", "C:/x", "a\\b", "a//b", "./a", "a/ /b", "a/\u{0}b",
            "ozel/x.md", "OZEL/x.md", ".depolar/y", ".Depolar/y/z",
        ] {
            assert!(build_uri("V", Some(f)).is_err(), "{f:?}");
        }
        assert!(build_uri("V", Some(&"a/".repeat(300))).is_err());
    }

    #[test]
    fn sondaki_nokta_ile_yasak_klasore_dolanilmaz() {
        // denetim: Windows "ozel." ve "ozel.." yollarını "ozel" klasörüne çözer
        for f in ["ozel./x.md", "ozel../x.md", ".depolar./y", "OZEL./x.md", "projeler/a./b.md"] {
            assert!(build_uri("V", Some(f)).is_err(), "{f:?}");
        }
        assert!(build_uri("V", Some("projeler/Masa/Masa.md")).is_ok());
    }

    #[test]
    fn yasak_klasor_her_derinlikte_ve_ozel_yazimi() {
        for f in ["projeler/ozel/x", "a/b/.depolar/c", "özel/x", "projeler/Özel/Gizli", "a/ÖZEL/b"] {
            assert!(build_uri("V", Some(f)).is_err(), "{f:?}");
        }
        assert!(build_uri("V", Some("projeler/Masa Çalışma/Masa Çalışma")).is_ok());
    }

    #[test]
    fn ozel_adli_alt_klasor_serbest() {
        assert!(build_uri("V", Some("projeler/ozel-notlar/x.md")).is_ok());
    }
}
