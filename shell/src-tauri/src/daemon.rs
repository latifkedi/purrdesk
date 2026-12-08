//! Daemon keşfi, kopuk süreç başlatma ve kabuk günlüğü (plan §4.2, K6).
use std::ffi::c_void;
use std::io::{Read, Seek, SeekFrom, Write};
use std::net::{SocketAddr, TcpStream};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU16, AtomicU32, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

const DETACHED_PROCESS: u32 = 0x0000_0008;
const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
const CREATE_BREAKAWAY_FROM_JOB: u32 = 0x0100_0000;

/// Başlatma günlüğünde her denemenin başı; kuyruk yalnız son denemeden okunur.
const START_HEADER: &str = "=== masa başlatma";
/// Başlangıç günlüğü bundan büyükse yeni denemede sıfırlanır.
const START_LOG_MAX: u64 = 256 * 1024;
const TAIL_LINES: usize = 20;
const TAIL_LINE_CHARS: usize = 400;
const TAIL_READ_BYTES: u64 = 64 * 1024;
const READY_LIMIT: Duration = Duration::from_secs(30);

/// Bağlı daemon'un gerçek portu (daemon.json'dan, `/health` pid eşleşmesiyle doğrulanmış); 0 = henüz yok.
/// Port kullanıcı başına otomatik seçildiği için sabit sayı yerine her yer (kasa borusu, url/tarayıcı koruması) bunu okur.
static CURRENT_PORT: AtomicU16 = AtomicU16::new(0);

pub(crate) fn current_port() -> Option<u16> {
    Some(CURRENT_PORT.load(Ordering::Relaxed)).filter(|p| *p != 0)
}

/// Bağlı daemon'un pid'i (kilit + /health ile doğrulanmış kayıttan); 0 = henüz yok. Kasa borusunun sunucusu bu
/// süreç olmalı (aynı adlı boruyu önceden açan başka süreç sahte onay/doldurma yanıtı veremesin).
static CURRENT_PID: AtomicU32 = AtomicU32::new(0);

pub(crate) fn current_pid() -> Option<u32> {
    Some(CURRENT_PID.load(Ordering::Relaxed)).filter(|p| *p != 0)
}

pub(crate) struct Env {
    pub(crate) root: PathBuf,
    pub(crate) data: PathBuf,
    /// Ayardaki tercih edilen port; `None` = kullanıcı başına otomatik (daemon seçer, daemon.json'a yazar).
    pub(crate) port: Option<u16>,
    pub(crate) python: PathBuf,
}

#[derive(Serialize, Deserialize)]
pub(crate) struct DaemonInfo {
    pub(crate) port: u16,
    pub(crate) token: String,
    #[serde(skip)]
    pub(crate) pid: u32,
}

/// Arayüze giden başlatma hatası: Türkçe neden, başlangıç günlüğünün yolu ve son stderr satırları.
#[derive(Serialize, Debug, Clone, PartialEq)]
pub(crate) struct StartError {
    pub(crate) reason: String,
    pub(crate) log_path: Option<String>,
    pub(crate) tail: Vec<String>,
}

impl StartError {
    pub(crate) fn plain(reason: impl Into<String>) -> Self {
        Self { reason: reason.into(), log_path: None, tail: Vec::new() }
    }

    fn with_log(reason: impl Into<String>, e: &Env) -> Self {
        let path = start_log_path(e);
        Self { reason: reason.into(), tail: read_tail(&path), log_path: Some(path.display().to_string()) }
    }
}

/// Depo kökü: MASA_ROOT, yoksa exe'den ya da çalışma klasöründen yukarı `masa.toml` aranır.
fn find_root() -> Option<PathBuf> {
    if let Ok(r) = std::env::var("MASA_ROOT") {
        return Some(r.into());
    }
    [std::env::current_exe().ok(), std::env::current_dir().ok()]
        .into_iter()
        .flatten()
        .find_map(|p| p.ancestors().find(|d| d.join("masa.toml").is_file()).map(Path::to_path_buf))
}

/// masa.local.toml, masa.toml'u ezer (daemon ile aynı kural).
fn setting(root: &Path, sec: &str, key: &str) -> Option<toml::Value> {
    ["masa.local.toml", "masa.toml"].iter().find_map(|f| {
        let text = std::fs::read_to_string(root.join(f)).ok()?;
        text.parse::<toml::Table>().ok()?.get(sec)?.get(key).cloned()
    })
}

/// `daemon.port` değeri: yoksa ya da 0 ise `None` (kullanıcı başına otomatik); tamsayı değilse ya da 0..=65535
/// dışındaysa sessizce kırpılmaz, hata olur (daemon ile aynı kural: config.py `_port_pref`).
pub(crate) fn parse_port(raw: Option<&toml::Value>) -> Result<Option<u16>, String> {
    match raw {
        None | Some(toml::Value::Integer(0)) => Ok(None),
        Some(toml::Value::Integer(v)) => u16::try_from(*v)
            .map(Some)
            .map_err(|_| format!("masa.toml daemon.port geçersiz: {v} (1-65535 ya da otomatik için 0 olmalı)")),
        Some(other) => Err(format!(
            "masa.toml daemon.port tamsayı olmalı (1-65535), gelen tür: {}",
            other.type_str()
        )),
    }
}

pub(crate) fn env() -> Result<&'static Env, String> {
    static ENV: OnceLock<Result<Env, String>> = OnceLock::new();
    ENV.get_or_init(|| {
        let root = find_root().ok_or("depo kökü bulunamadı (masa.toml yok; MASA_ROOT ayarla)")?;
        let data = root.join(
            setting(&root, "paths", "data_dir")
                .and_then(|v| v.as_str().map(String::from))
                .unwrap_or("data".into()),
        );
        let port = parse_port(setting(&root, "daemon", "port").as_ref())?;
        let python = std::env::var("MASA_PYTHONW")
            .map(PathBuf::from)
            .unwrap_or_else(|_| root.join(".venv/Scripts/pythonw.exe"));
        Ok(Env { root, data, port, python })
    })
    .as_ref()
    .map_err(Clone::clone)
}

/// Kabuk günlüğü: yalnız olay metni (token ve içerik asla).
pub(crate) fn log(msg: &str) {
    if let Ok(e) = env() {
        let _ = std::fs::create_dir_all(e.data.join("logs"));
        let t = std::time::UNIX_EPOCH.elapsed().map(|d| d.as_secs()).unwrap_or(0);
        if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(e.data.join("logs/shell.log")) {
            let _ = writeln!(f, "{t} {msg}");
        }
    }
}

fn connect(port: u16) -> Option<TcpStream> {
    TcpStream::connect_timeout(&SocketAddr::from(([127, 0, 0, 1], port)), Duration::from_millis(500)).ok()
}

/// `GET /health` bir Masa daemon'undan yanıt veriyorsa o daemon'un pid'i.
fn health_pid(port: u16) -> Option<u32> {
    let mut s = connect(port)?;
    let _ = s.set_read_timeout(Some(Duration::from_secs(2)));
    write!(s, "GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n").ok()?;
    let mut buf = String::new();
    let _ = (&s).take(8192).read_to_string(&mut buf);
    let v = serde_json::from_str::<serde_json::Value>(buf.split("\r\n\r\n").nth(1)?).ok()?;
    if v["ok"] != true || v.get("protocol_version").is_none() {
        return None;
    }
    v["pid"].as_u64().and_then(|p| u32::try_from(p).ok())
}

/// daemon.json'daki kayıt hazır mı: önce bu kurulumun kilidi (`daemon.lock`) gerçekten tutulmalı, sonra `/health`
/// aynı pid'i söylemeli. Kilit boşsa kayıt bayattır (daemon ölmüş): eski portu alan yerel süreç eski pid'i taklit
/// etse bile (sahte /health ya da pid yeniden kullanımı) token o porta asla verilmez. Pid eşleşmesi ayrıca bayat
/// dosyadaki portu sonradan alan başka kullanıcının daemon'unu ayırır.
fn ready(e: &Env) -> Option<DaemonInfo> {
    #[derive(Deserialize)]
    struct Recorded {
        port: u16,
        token: String,
        pid: Option<u32>,
    }
    if !daemon_lock_held(e) {
        return None;
    }
    let text = std::fs::read_to_string(e.data.join("runtime/daemon.json")).ok()?;
    let r: Recorded = serde_json::from_str(&text).ok()?;
    let pid = r.pid.filter(|p| *p != 0)?;
    (r.port != 0 && health_pid(r.port) == Some(pid)).then_some(DaemonInfo { port: r.port, token: r.token, pid })
}

#[repr(C)]
struct Overlapped {
    internal: usize,
    internal_high: usize,
    offset: u32,
    offset_high: u32,
    event: *mut c_void,
}

#[link(name = "kernel32")]
extern "system" {
    fn LockFileEx(file: *mut c_void, flags: u32, reserved: u32, low: u32, high: u32, ov: *mut Overlapped) -> i32;
    fn UnlockFileEx(file: *mut c_void, reserved: u32, low: u32, high: u32, ov: *mut Overlapped) -> i32;
}

/// Bu kurulumun daemon'u çalışıyor ya da açılıyor mu? Daemon süreç ömrü boyunca `runtime/daemon.lock`'un ilk baytını
/// kilitler (runtime.py `acquire_instance_lock`); kilit alınabiliyorsa hemen bırakılır ve "yok" denir. Port yerine
/// kilit: aynı porttaki başka kullanıcının daemon'u "bizimki" sanılmaz; süreç ölünce kilit kendiliğinden düşer.
fn daemon_lock_held(e: &Env) -> bool {
    use std::os::windows::io::AsRawHandle;
    let Ok(f) = std::fs::OpenOptions::new().read(true).write(true).open(e.data.join("runtime/daemon.lock")) else {
        return false;
    };
    let h = f.as_raw_handle();
    let mut ov = Overlapped { internal: 0, internal_high: 0, offset: 0, offset_high: 0, event: std::ptr::null_mut() };
    // SAFETY: tanıtıcı `f` yaşadıkça geçerli; OVERLAPPED yerel ve çağrı boyunca yaşıyor.
    // LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY: beklemez.
    unsafe {
        if LockFileEx(h, 0x2 | 0x1, 0, 1, 0, &mut ov) != 0 {
            UnlockFileEx(h, 0, 1, 0, &mut ov);
            false
        } else {
            true
        }
    }
}

pub(crate) fn start_log_path(e: &Env) -> PathBuf {
    e.data.join("logs").join("daemon-start.log")
}

/// Son denemenin (son başlık sonrası) son TAIL_LINES satırı; UTF-8 olmayan bayt kayıpsız değil ama güvenli çözülür.
fn tail_of(bytes: &[u8]) -> Vec<String> {
    let text = String::from_utf8_lossy(bytes);
    let last = text.rfind(START_HEADER).map_or(&text[..], |i| &text[i..]);
    let lines: Vec<String> = last
        .lines()
        .skip(usize::from(last.starts_with(START_HEADER)))
        .map(str::trim_end)
        .filter(|l| !l.is_empty())
        .map(|l| {
            if l.chars().count() > TAIL_LINE_CHARS {
                l.chars().take(TAIL_LINE_CHARS).chain(['…']).collect()
            } else {
                l.to_string()
            }
        })
        .collect();
    lines[lines.len().saturating_sub(TAIL_LINES)..].to_vec()
}

fn read_tail(path: &Path) -> Vec<String> {
    let Ok(mut f) = std::fs::File::open(path) else { return Vec::new() };
    let len = f.metadata().map(|m| m.len()).unwrap_or(0);
    if f.seek(SeekFrom::Start(len.saturating_sub(TAIL_READ_BYTES))).is_err() {
        return Vec::new();
    }
    let mut buf = Vec::new();
    let _ = f.read_to_end(&mut buf);
    tail_of(&buf)
}

/// Başlangıç günlüğünü açar (büyükse sıfırlar) ve deneme başlığını yazar; tanıtıcı daemon'un stdout/stderr'i olur.
fn open_start_log(e: &Env) -> std::io::Result<std::fs::File> {
    let path = start_log_path(e);
    std::fs::create_dir_all(path.parent().unwrap_or(&e.data))?;
    let big = std::fs::metadata(&path).is_ok_and(|m| m.len() > START_LOG_MAX);
    if big {
        std::fs::write(&path, b"")?;
    }
    let mut f = std::fs::OpenOptions::new().create(true).append(true).open(&path)?;
    let t = std::time::UNIX_EPOCH.elapsed().map(|d| d.as_secs()).unwrap_or(0);
    writeln!(f, "{START_HEADER} {t} ===")?;
    Ok(f)
}

/// Daemon `-I` (yalıtılmış kip) ile başlar: kullanıcının hiçbir PYTHON* değişkeni, kullanıcı site'ı ve çalışma klasörü
/// (gölge modül) daemon'u etkilemez; `-B` .pyc yazmaz, `-X utf8` UTF-8 kipi. Ortama HİÇBİR değişken eklenmez/silinmez:
/// daemon'un açtığı kullanıcı terminalleri kullanıcının ortamını aynen görür (PYTHONSAFEPATH/PYTHONPATH sızmaz).
/// daemon/src sys.path'e ortamla değil argümanla eklenir (src'deki bir sitecustomize.py da site aşamasında görülmez).
const DAEMON_BASLAT: &str =
    "import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module('masa_daemon', run_name='__main__', alter_sys=True)";

/// Daemon komutu (saf: global ortamı okumaz). Çalışma klasörü kurulum kökü değil veri klasörü.
fn daemon_komutu(e: &Env) -> Command {
    let mut cmd = Command::new(&e.python);
    cmd.args(["-I", "-B", "-X", "utf8", "-c", DAEMON_BASLAT])
        .arg(e.root.join("daemon").join("src"))
        .arg("--root")
        .arg(&e.root)
        .arg("--managed")
        .current_dir(&e.data);
    cmd
}

fn spawn_daemon(e: &Env) -> Result<Child, StartError> {
    if !e.python.is_file() {
        return Err(StartError::plain(format!(
            "Python ortamı bulunamadı: {}. Purrdesk kurulumunu yeniden çalıştır (onarım) ya da MASA_PYTHONW ile yolu belirt.",
            e.python.display()
        )));
    }
    let base = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP;
    let mut last = String::new();
    // Önce Job'dan kopuk (K6); Job izin vermiyorsa bayraksız geri düş.
    for flags in [base | CREATE_BREAKAWAY_FROM_JOB, base] {
        // stdout/stderr başlangıç günlüğüne: günlük kurulmadan önceki çökmeler (içe aktarma, bozuk TOML) kaybolmasın.
        let (out, err) = match open_start_log(e).and_then(|f| Ok((f.try_clone()?, f))) {
            Ok((o, r)) => (Stdio::from(o), Stdio::from(r)),
            Err(_) => (Stdio::null(), Stdio::null()),
        };
        let _ = std::fs::create_dir_all(&e.data);
        match daemon_komutu(e)
            .creation_flags(flags)
            .stdin(Stdio::null())
            .stdout(out)
            .stderr(err)
            .spawn()
        {
            Ok(c) => {
                log(&format!("daemon başlatıldı pid={} bayrak={flags:#x}", c.id()));
                return Ok(c);
            }
            Err(err) => last = err.to_string(),
        }
    }
    Err(StartError::with_log(format!("Daemon başlatılamadı: {last}"), e))
}

/// Erken çıkan daemon için okunur neden; stderr kuyruğundaki bilinen izlere bakar.
fn exit_reason(code: Option<i32>, tail: &[String]) -> String {
    let has = |s: &str| tail.iter().any(|l| l.contains(s));
    let code = code.map_or("bilinmiyor".to_string(), |c| c.to_string());
    if code == "3" {
        "Eski bir Purrdesk süreci hâlâ çalışıyor (önceki sürümün daemon'u). Görev Yöneticisi'nden Purrdesk'e ait python süreçlerini kapatıp Purrdesk'i yeniden aç.".to_string()
    } else if code == "2" {
        "Daemon için boş port bulunamadı: denenen portların hepsi başka programlarda. masa.local.toml içinde [daemon] port ile boş bir port verip yeniden dene.".to_string()
    } else if has("ModuleNotFoundError") || has("ImportError") {
        format!("Daemon açılamadı: Python paketi eksik ya da .venv bozuk (Purrdesk kurulumunu yeniden çalıştır: onarım). Çıkış kodu {code}.")
    } else if has("TOMLDecodeError") {
        format!("Daemon açılamadı: ayar dosyası (masa.toml / masa.local.toml) okunamadı. Çıkış kodu {code}.")
    } else {
        format!("Daemon açılırken kapandı (çıkış kodu {code}).")
    }
}

fn alive(child: &mut Option<Child>) -> bool {
    child.as_mut().is_some_and(|c| matches!(c.try_wait(), Ok(None)))
}

/// Çalışan daemon'u bulur; yoksa kopuk başlatır ve en çok `limit` bekler (ilk kurulumda .venv/antivirüs yavaşlığı).
/// Port kullanıcı başına daemon tarafından seçilir; kabuk portu yalnız daemon.json'dan öğrenir (pid eşleşmeli).
/// Bu kurulumun daemon'u (kilit) yaşadıkça beklenir; kilit boşsa ve çocuk yoksa başlatılır. Çocuk erken çıkarsa
/// beklemeden neden + stderr kuyruğu döner.
fn ensure_with(e: &Env, child: &mut Option<Child>, limit: Duration) -> Result<DaemonInfo, StartError> {
    if let Some(i) = ready(e) {
        return Ok(i);
    }
    if !alive(child) {
        *child = None;
        if !daemon_lock_held(e) {
            *child = Some(spawn_daemon(e).inspect_err(|m| log(&m.reason))?);
        }
    }
    let start = Instant::now();
    while start.elapsed() < limit {
        if let Some(i) = ready(e) {
            return Ok(i);
        }
        let exited = child.as_mut().and_then(|c| c.try_wait().ok().flatten());
        if let Some(status) = exited {
            *child = None;
            let code = status.code();
            log(&format!("daemon erken çıktı kod={code:?}"));
            if code == Some(0) {
                // 0: bu kurulumun daemon'u zaten çalışıyor/açılıyor (kilit onda) ya da daemon kendini kapattı
                // (sihirbaz sonrası yeniden başlatma). Kilit boşsa yeni ayarlarla başlat, değilse hazır olmasını bekle.
                std::thread::sleep(Duration::from_millis(300));
                if let Some(i) = ready(e) {
                    return Ok(i);
                }
                if !daemon_lock_held(e) {
                    *child = Some(spawn_daemon(e).inspect_err(|m| log(&m.reason))?);
                }
                continue;
            }
            let mut err = StartError::with_log("", e);
            err.reason = exit_reason(code, &err.tail);
            return Err(err);
        }
        if child.is_none() && !daemon_lock_held(e) {
            // Kendini yeniden başlatan (sihirbaz sonrası) ya da çöken eski daemon kilidi bıraktı: yenisini başlat.
            *child = Some(spawn_daemon(e).inspect_err(|m| log(&m.reason))?);
            continue;
        }
        std::thread::sleep(Duration::from_millis(150));
    }
    let msg = format!("Daemon {} sn içinde hazır olmadı. Tekrar deneyebilirsin; sürerse günlüğe bak.", limit.as_secs());
    log(&msg);
    Err(StartError::with_log(msg, e))
}

pub(crate) fn ensure_daemon() -> Result<DaemonInfo, StartError> {
    static LOCK: Mutex<Option<Child>> = Mutex::new(None);
    let mut child = LOCK.lock().unwrap_or_else(|p| p.into_inner());
    let e = env().map_err(StartError::plain)?;
    let info = ensure_with(e, &mut child, READY_LIMIT)?;
    CURRENT_PORT.store(info.port, Ordering::Relaxed);
    CURRENT_PID.store(info.pid, Ordering::Relaxed);
    Ok(info)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpListener;

    #[test]
    fn parse_port_gecerli_ve_gecersiz_degerler() {
        assert_eq!(parse_port(None), Ok(None), "ayar yoksa kullanıcı başına otomatik");
        assert_eq!(parse_port(Some(&toml::Value::Integer(0))), Ok(None), "0 = otomatik");
        assert_eq!(parse_port(Some(&toml::Value::Integer(8771))), Ok(Some(8771)));
        assert_eq!(parse_port(Some(&toml::Value::Integer(65535))), Ok(Some(65535)));
        assert!(parse_port(Some(&toml::Value::Integer(-1))).is_err());
        assert!(parse_port(Some(&toml::Value::Integer(65536))).is_err());
        assert!(
            parse_port(Some(&toml::Value::Integer(8770 + 65536))).is_err(),
            "as u16 taşması ile 8770'e dönmemeli"
        );
        for bad in [
            toml::Value::String("8770".into()),
            toml::Value::Boolean(true),
            toml::Value::Float(8770.0),
        ] {
            let err = parse_port(Some(&bad)).unwrap_err();
            assert!(err.contains("tamsayı"), "beklenmeyen hata: {err}");
        }
    }

    #[test]
    fn parse_port_toml_metin_degerini_hata_verir() {
        let root = std::env::temp_dir().join(format!("masa_port_test_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
        std::fs::write(root.join("masa.toml"), "[daemon]\nport = \"8770\"\n").unwrap();
        let err = parse_port(setting(&root, "daemon", "port").as_ref()).unwrap_err();
        assert!(err.contains("tamsayı"), "sessizce 8770'e düşmemeli: {err}");
        let _ = std::fs::remove_dir_all(&root);
    }

    /// Sahte `/health`: her bağlantıya verilen gövdeyle yanıt verir (en çok `n` bağlantı).
    fn fake_health(body: &'static str, n: usize) -> (u16, std::thread::JoinHandle<()>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let handle = std::thread::spawn(move || {
            for _ in 0..n {
                if let Ok((mut stream, _)) = listener.accept() {
                    let mut req = [0u8; 1024];
                    let _ = stream.read(&mut req);
                    let resp = format!(
                        "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                        body.len()
                    );
                    let _ = stream.write_all(resp.as_bytes());
                    let _ = stream.flush();
                    let _ = stream.shutdown(std::net::Shutdown::Write);
                    let _ = stream.read(&mut req);
                }
            }
        });
        (port, handle)
    }

    #[test]
    fn test_health_pid_masa_yabanci_ve_kapali() {
        let (port, h) = fake_health(r#"{"ok":true,"protocol_version":1,"pid":4321}"#, 1);
        assert_eq!(health_pid(port), Some(4321));
        let _ = h.join();
        let (port, h) = fake_health("merhaba", 1);
        assert_eq!(health_pid(port), None, "Masa olmayan program");
        let _ = h.join();
        assert_eq!(health_pid(free_port()), None, "kapalı port");
    }

    #[test]
    fn test_bayat_daemon_json_baskasinin_daemonuna_token_vermez() {
        // Bayat kayıttaki portu başka kullanıcının Masa daemon'u almış: /health pid'i farklı -> hazır sayılmaz
        let (port, h) = fake_health(r#"{"ok":true,"protocol_version":1,"pid":4321}"#, 2);
        let e = fake_env("bayat", "@echo off\r\n", None);
        std::fs::create_dir_all(e.data.join("runtime")).unwrap();
        let json = |pid: u32| format!(r#"{{"port":{port},"pid":{pid},"token":"t"}}"#);
        let held = hold_lock(&e);
        std::fs::write(e.data.join("runtime/daemon.json"), json(99)).unwrap();
        assert!(ready(&e).is_none());
        std::fs::write(e.data.join("runtime/daemon.json"), json(4321)).unwrap();
        let info = ready(&e).expect("kilit tutuluyor ve pid eşleşince hazır");
        assert_eq!((info.port, info.token.as_str()), (port, "t"));
        drop(held);
        let _ = h.join();
        let _ = std::fs::remove_dir_all(&e.root);
    }

    #[test]
    fn test_kilit_bosken_sahte_health_eski_pidi_taklit_etse_de_token_vermez() {
        // Daemon ölmüş (kilit boş), daemon.json bayat. Yerel saldırgan eski portu alıp /health'te kayıttaki pid'i
        // döndürüyor (ya da pid yeniden kullanıldı): kayıt güvenilmez, token verilmez, health'e bağlanılmaz.
        let (port, h) = fake_health(r#"{"ok":true,"protocol_version":1,"pid":4321}"#, 1);
        let e = fake_env("sahte health", "@echo off\r\n", None);
        std::fs::create_dir_all(e.data.join("runtime")).unwrap();
        std::fs::write(e.data.join("runtime/daemon.json"), format!(r#"{{"port":{port},"pid":4321,"token":"t"}}"#))
            .unwrap();
        assert!(ready(&e).is_none(), "kilit dosyası yok");
        drop(hold_lock(&e));
        assert!(ready(&e).is_none(), "kilit dosyası var ama sahibi kapandı");
        // Sahte sunucu hiç istek almadı: kilit boşken /health'e bile gidilmez. Bağlantıyı kendimiz tüketip kapatırız.
        assert_eq!(health_pid(port), Some(4321));
        let _ = h.join();
        let _ = std::fs::remove_dir_all(&e.root);
    }

    /// Daemon'un tuttuğu kilidi taklit eder (ayrı tanıtıcı: kilitler tanıtıcı başınadır).
    fn hold_lock(e: &Env) -> std::fs::File {
        use std::os::windows::io::AsRawHandle;
        std::fs::create_dir_all(e.data.join("runtime")).unwrap();
        let f = std::fs::OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(e.data.join("runtime/daemon.lock"))
            .unwrap();
        let mut ov = Overlapped { internal: 0, internal_high: 0, offset: 0, offset_high: 0, event: std::ptr::null_mut() };
        // SAFETY: tanıtıcı `f` yaşıyor, OVERLAPPED yerel.
        assert_ne!(unsafe { LockFileEx(f.as_raw_handle(), 0x3, 0, 1, 0, &mut ov) }, 0);
        f
    }

    #[test]
    fn test_kilit_yoklamasi() {
        let e = fake_env("kilit", "@echo off\r\n", None);
        assert!(!daemon_lock_held(&e), "dosya yok");
        let held = hold_lock(&e);
        assert!(daemon_lock_held(&e));
        assert!(daemon_lock_held(&e), "yoklama kilidi bozmaz");
        drop(held);
        assert!(!daemon_lock_held(&e), "sahip kapanınca kilit düşer");
        assert!(!daemon_lock_held(&e), "yoklama kilidi bırakır");
        let _ = std::fs::remove_dir_all(&e.root);
    }

    fn free_port() -> u16 {
        TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port()
    }

    /// Türkçe ve boşluklu geçici kök; sahte "python" bir .cmd betiği.
    fn fake_env(name: &str, script: &str, port: Option<u16>) -> Env {
        let root = std::env::temp_dir().join(format!("masa test Çalış ğüş {name} {}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
        let python = root.join("sahte python.cmd");
        std::fs::write(&python, script).unwrap();
        Env { data: root.join("veri"), root, port, python }
    }

    #[test]
    fn test_tail_son_deneme_ve_utf8_olmayan_bayt() {
        let mut bytes = format!("{START_HEADER} 1 ===\neski hata\n").into_bytes();
        bytes.extend_from_slice(format!("{START_HEADER} 2 ===\nTraceback\n").as_bytes());
        bytes.extend_from_slice(b"bozuk \xff\xfe bayt\r\n\n");
        let tail = tail_of(&bytes);
        assert_eq!(tail.len(), 2);
        assert_eq!(tail[0], "Traceback");
        assert!(tail[1].starts_with("bozuk ") && tail[1].contains('\u{fffd}'));
    }

    #[test]
    fn test_tail_cok_uzun_kesilir() {
        let mut s = String::new();
        for i in 0..500 {
            s.push_str(&format!("satır {i}\n"));
        }
        s.push_str(&"ş".repeat(5000));
        let tail = tail_of(s.as_bytes());
        assert_eq!(tail.len(), TAIL_LINES);
        assert_eq!(tail[0], "satır 481");
        assert_eq!(tail.last().unwrap().chars().count(), TAIL_LINE_CHARS + 1);
    }

    #[test]
    fn test_exit_reason() {
        let imp = vec!["ModuleNotFoundError: No module named 'uvicorn'".to_string()];
        assert!(exit_reason(Some(1), &imp).contains("Python paketi eksik"));
        assert!(exit_reason(Some(1), &["tomllib.TOMLDecodeError: x".into()]).contains("ayar dosyası"));
        assert_eq!(exit_reason(None, &[]), "Daemon açılırken kapandı (çıkış kodu bilinmiyor).");
        assert!(exit_reason(Some(3), &[]).contains("Eski bir Purrdesk süreci"));
    }

    #[test]
    fn test_daemon_komutu_yalitilmis_ve_ortama_dokunmaz() {
        let e = Env {
            root: PathBuf::from(r"C:\Masa Kök"),
            data: PathBuf::from(r"C:\Masa Kök\data"),
            port: None,
            python: PathBuf::from(r"C:\py\pythonw.exe"),
        };
        let cmd = daemon_komutu(&e);
        assert_eq!(cmd.get_envs().count(), 0, "daemon ortamına değişken eklenmez/silinmez (terminallere sızmaz)");
        let args: Vec<String> = cmd.get_args().map(|a| a.to_string_lossy().into_owned()).collect();
        let src = e.root.join("daemon").join("src").to_string_lossy().into_owned();
        let root = e.root.to_string_lossy().into_owned();
        assert_eq!(
            args,
            ["-I", "-B", "-X", "utf8", "-c", DAEMON_BASLAT, src.as_str(), "--root", root.as_str(), "--managed"]
        );
        assert_eq!(cmd.get_current_dir(), Some(e.data.as_path()), "cwd kurulum kökü değil");
    }

    #[test]
    fn test_daemon_gercek_baslatmada_izole_ortam_ve_cwd() {
        // Global ortam değiştirilmez (paralel testlerle yarış yok); sahte python kendi gördüğünü yazar.
        let script = "@echo off\r\necho ARGS[%1] SAFE[%PYTHONSAFEPATH%] PP[%PYTHONPATH%] CWD[%CD%] 1>&2\r\nexit /b 1\r\n";
        let e = fake_env("izole", script, None);
        let err = ensure_with(&e, &mut None, Duration::from_secs(20)).err().unwrap();
        let satir = err.tail.iter().find(|l| l.contains("SAFE[")).cloned().unwrap_or_default();
        let _ = std::fs::remove_dir_all(&e.root);
        assert!(satir.contains("ARGS[-I]"), "{satir}");
        let ust = |ad: &str| std::env::var(ad).unwrap_or_default();
        assert!(satir.contains(&format!("SAFE[{}]", ust("PYTHONSAFEPATH"))), "PYTHONSAFEPATH eklenmemeli: {satir}");
        if std::env::var_os("PYTHONPATH").is_none() {
            assert!(satir.contains("PP[]"), "PYTHONPATH eklenmemeli: {satir}");
        }
        // cmd çıktısı OEM kod sayfasında: Türkçe harfler bozulur, yolun ASCII sonu karşılaştırılır
        assert!(satir.contains(&format!("izole {}\\veri]", std::process::id())), "{satir}");
    }

    #[test]
    fn test_python_yok() {
        let e = Env {
            root: std::env::temp_dir(),
            data: std::env::temp_dir(),
            port: None,
            python: std::env::temp_dir().join("olmayan klasör\\pythonw.exe"),
        };
        let err = ensure_with(&e, &mut None, Duration::from_secs(1)).err().unwrap();
        assert!(err.reason.starts_with("Python ortamı bulunamadı"), "{}", err.reason);
    }

    #[test]
    fn test_erken_cikis_stderr_kuyrugu() {
        let script = "@echo off\r\necho Traceback (most recent call last): 1>&2\r\necho ModuleNotFoundError: No module named 'fastapi' 1>&2\r\nexit /b 1\r\n";
        let e = fake_env("erken", script, None);
        let started = Instant::now();
        let err = ensure_with(&e, &mut None, Duration::from_secs(20)).err().unwrap();
        assert!(started.elapsed() < Duration::from_secs(10), "erken çıkış beklenmeden bildirilmeli");
        assert!(err.reason.contains("Python paketi eksik"), "{}", err.reason);
        assert!(err.reason.contains("Çıkış kodu 1"), "{}", err.reason);
        assert!(err.tail.iter().any(|l| l.contains("No module named 'fastapi'")), "{:?}", err.tail);
        let log = err.log_path.unwrap();
        assert!(log.contains("Çalış ğüş") && log.ends_with("daemon-start.log"));
        let _ = std::fs::remove_dir_all(&e.root);
    }

    #[test]
    fn test_kilit_tutulurken_ikinci_daemon_baslatilmaz_ve_beklenir() {
        // Bu kurulumun daemon'u açılıyor (kilit onda, daemon.json henüz yok): kabuk ikinci süreç başlatmaz, bekler.
        let script = "@echo off\r\necho baslatildi> \"%~dp0isaret.txt\"\r\n";
        let e = fake_env("yavas", script, None);
        let held = hold_lock(&e);
        let started = Instant::now();
        let err = ensure_with(&e, &mut None, Duration::from_secs(3)).err().unwrap();
        assert!(started.elapsed() >= Duration::from_secs(3));
        assert!(err.reason.contains("hazır olmadı"), "{}", err.reason);
        assert!(!e.root.join("isaret.txt").exists(), "kilit tutulurken daemon başlatılmamalı");
        drop(held);
        let _ = std::fs::remove_dir_all(&e.root);
    }

    #[test]
    fn test_bos_port_yok_cikis_kodu_2() {
        let script = "@echo off\r\necho HATA: 127.0.0.1 uzerinde bos port bulunamadi 1>&2\r\nexit /b 2\r\n";
        let e = fake_env("portyok", script, None);
        let started = Instant::now();
        let err = ensure_with(&e, &mut None, Duration::from_secs(20)).err().unwrap();
        assert!(started.elapsed() < Duration::from_secs(10));
        assert!(err.reason.contains("boş port bulunamadı"), "{}", err.reason);
        assert!(err.tail.iter().any(|l| l.contains("bos port")), "{:?}", err.tail);
        let _ = std::fs::remove_dir_all(&e.root);
    }

    #[test]
    fn test_kendini_kapatan_daemon_kilit_bosken_yeniden_baslatilir() {
        // Çıkış 0 ve kilit boş (sihirbaz sonrası yeniden başlatma): yeni süreç başlatılır (sayaç 2'ye çıkar).
        let script = "@echo off\r\necho x>> \"%~dp0sayac.txt\"\r\nexit /b 0\r\n";
        let e = fake_env("yeniden", script, None);
        let _ = ensure_with(&e, &mut None, Duration::from_secs(2));
        let n = std::fs::read_to_string(e.root.join("sayac.txt")).unwrap_or_default().lines().count();
        assert!(n >= 2, "yeniden başlatılmadı: {n}");
        let _ = std::fs::remove_dir_all(&e.root);
    }
}
