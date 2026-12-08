"""W2-H kasa: şifreleme gidiş-dönüş, bozuk/kesik dosya, yanlış parola gecikmesi, içe aktarım uç noktaları,
site onayı, boşta kilit, salt-okuma kapsamı ve sızıntı (protokol/olay/log/MCP çıktısında test şifresi yok).

Tüm parolalar açıkça sahtedir. Gerçek pano kullanılmaz (kullanıcının panosunu ezmesin): sahte pano enjekte edilir.
"""

import json
import logging
import sys
import threading
import unicodedata
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from masa_daemon import auth, config, protocol as p
from masa_daemon.app import create_app
from masa_daemon.kasa import crypto, importer
from masa_daemon.kasa.service import KasaService, retry_delay_s
from masa_daemon.kasa.winapi import dpapi_protect, dpapi_unprotect
from masa_daemon.ws_control import ControlError

ROOT = Path(__file__).resolve().parents[2]
FAST = {"t": 1, "m_kib": 8192, "p": 1}
SAHTE = "Sahte-Ana-Parola-Ğüşİı-🔑-123"
SITE_SIFRE = "sahte-site-sifresi-ZZ9"
CSV_SIFRE = 'sahte,"virgul\nsatir'


class FakeClip:
    def __init__(self) -> None:
        self.text: str | None = None
        self.seq = 0
        self.cleared = 0

    def set_text(self, text: str) -> int:
        self.text, self.seq = text, self.seq + 1
        return self.seq

    def clear_if(self, seq: int) -> bool:
        if seq != self.seq:
            return False
        self.text, self.cleared = None, self.cleared + 1
        return True


def make(tmp_path: Path, clip: FakeClip | None = None, **kw) -> KasaService:
    clip = clip or FakeClip()
    return KasaService(tmp_path, clipboard=lambda: clip, kdf=FAST,
                       protect=kw.pop("protect", lambda b: b"P" + b), unprotect=kw.pop("unprotect", lambda b: b[1:]),
                       **kw)


def G(s: KasaService, action: str, target: str = "") -> str:
    """Testte kabuğun (Tauri) kullanıcı hareketinden sonra borudan alacağı onay belirteci."""
    return s.grants.issue(action, target)


def bw_json(items: list, **extra) -> str:
    return json.dumps({"encrypted": False, "folders": [{"id": "f1", "name": "İş"}], "items": items, **extra})


def login(name: str, uri: str, user: str, pw: str, **extra) -> dict:
    return {"type": 1, "name": name, "folderId": "f1", "notes": extra.pop("notes", None),
            "login": {"username": user, "password": pw, "uris": [{"uri": uri}], "totp": extra.pop("totp", None)},
            **extra}


@pytest.fixture
def svc(tmp_path):
    s = make(tmp_path)
    s.setup(p.KasaSetupParams(password=SAHTE, grant=G(s, "setup")))
    return s


def import_items(svc: KasaService, tmp_path: Path, items: list, name: str = "bw.json") -> p.KasaImportResult:
    src = tmp_path / "indir" / name
    src.parent.mkdir(exist_ok=True)
    src.write_text(bw_json(items), encoding="utf-8")
    return svc.import_file(p.KasaImportParams(path=str(src), grant=G(svc, "import", str(src))))


# ---------------------------------------------------------------- kripto

def test_gidis_donus_ve_her_yazimda_yeni_nonce():
    kdf = crypto.KdfParams.new(**FAST)
    key = crypto.derive_key(SAHTE, kdf)
    a = crypto.encrypt({"entries": [{"password": SITE_SIFRE}]}, key, kdf, {"idle_minutes": 5})
    b = crypto.encrypt({"entries": [{"password": SITE_SIFRE}]}, key, kdf, {"idle_minutes": 5})
    assert SITE_SIFRE.encode() not in a and SAHTE.encode("utf-8") not in a
    ea, eb = crypto.parse(a), crypto.parse(b)
    assert ea.nonce != eb.nonce
    assert crypto.decrypt(ea, key)["entries"][0]["password"] == SITE_SIFRE


def test_baslik_degisirse_cozulmez_ve_kesik_dosya_bicim_hatasi():
    kdf = crypto.KdfParams.new(**FAST)
    key = crypto.derive_key(SAHTE, kdf)
    blob = crypto.encrypt({"entries": []}, key, kdf, {"idle_minutes": 5})
    obj = json.loads(blob)
    obj["settings"]["idle_minutes"] = 240  # AAD: ayar sessizce değiştirilemez
    with pytest.raises(crypto.KasaAuthError):
        crypto.decrypt(crypto.parse(json.dumps(obj).encode()), key)
    for bad in (blob[: len(blob) // 2], b"", b"\xff\xfe", b'{"format":"baska"}', b"[1]"):
        with pytest.raises(crypto.KasaFormatError):
            crypto.parse(bad)


def test_kdf_sinirlari_dos_engeller():
    kdf = crypto.KdfParams.new(**FAST)
    obj = json.loads(crypto.encrypt({}, crypto.derive_key(SAHTE, kdf), kdf, {}))
    obj["kdf"]["m_kib"] = 64 * 1024 * 1024  # 64 GiB isteyen kurcalanmış başlık
    with pytest.raises(crypto.KasaFormatError):
        crypto.parse(json.dumps(obj).encode())
    obj["kdf"]["m_kib"], obj["kdf"]["t"] = 8192, True  # bool tam sayı sayılmaz
    with pytest.raises(crypto.KasaFormatError):
        crypto.parse(json.dumps(obj).encode())


def test_turkce_emoji_parola_nfc_nfd_ayni_anahtar():
    kdf = crypto.KdfParams.new(**FAST)
    nfd = unicodedata.normalize("NFD", SAHTE)
    assert nfd != SAHTE
    assert crypto.derive_key(nfd, kdf) == crypto.derive_key(SAHTE, kdf)
    with pytest.raises(ValueError):
        crypto.derive_key("kisa", kdf)
    with pytest.raises(ValueError):
        crypto.derive_key("abc\ud800defgh", kdf)  # eşlenmemiş vekil


def test_wipe_anahtari_sifirlar():
    buf = bytearray(b"\x01" * 32)
    crypto.wipe(buf)
    assert buf == bytearray(32)


def test_dpapi_gercek_gidis_donus():
    blob = dpapi_protect(b"sahte-anahtar")
    assert blob != b"sahte-anahtar" and dpapi_unprotect(blob) == b"sahte-anahtar"


# ---------------------------------------------------------------- servis: açma/kilit

def test_kur_kilitle_ac_yanlis_parola_gecikme_kalici(tmp_path, svc):
    assert svc.status().unlocked and svc.path.exists()
    with pytest.raises(ControlError) as e:
        svc.setup(p.KasaSetupParams(password=SAHTE))
    assert e.value.code == "bad_request"
    svc.lock()
    assert not svc.status().unlocked
    for i in range(3):
        with pytest.raises(ControlError) as e:
            svc.unlock(p.KasaUnlockParams(password="sahte-yanlis-parola"))
        assert e.value.code == "unauthorized" and SAHTE not in e.value.message
    # 3. yanlıştan sonra gecikme: doğru parola bile beklemeli; yeni servis örneği (daemon yeniden başladı) de bilir
    again = make(tmp_path)
    with pytest.raises(ControlError) as e:
        again.unlock(p.KasaUnlockParams(password=SAHTE))
    assert e.value.code == "busy" and again.status().retry_after_ms > 0
    again.wall = lambda: 10**12  # süre geçti
    assert again.unlock(p.KasaUnlockParams(password=SAHTE)).unlocked
    assert again._attempts() == (0, 0.0)


def test_gecikme_takvimi():
    assert [retry_delay_s(n) for n in (0, 1, 2, 3, 4, 10, 40)] == [0, 0, 0, 2, 4, 256, 300]


def test_kilitlenince_anahtar_sifirlanir_ve_komutlar_reddedilir(svc):
    key = svc._key
    svc.lock()
    assert key == bytearray(len(key)) and svc._key is None
    for call in (lambda: svc.list(p.KasaListParams(grant=G(svc, "list"))), lambda: svc.copy(p.KasaCopyParams(id="ab"))):
        with pytest.raises(ControlError) as e:
            call()
        assert e.value.code == "locked"


def test_bosta_zaman_asimi_kilitler(svc):
    now = [1000.0]
    svc.monotonic = lambda: now[0]
    svc._touch()
    now[0] += 15 * 60 - 1
    assert svc.status().unlocked
    now[0] += 2
    assert not svc.status().unlocked


def test_lookup_bosta_sayacini_uzatmaz(tmp_path, svc):
    import_items(svc, tmp_path, [login("Örnek", "https://ornek.com/giris", "u", SITE_SIFRE)])
    now = [1000.0]
    svc.monotonic = lambda: now[0]
    svc._touch()
    for _ in range(20):  # ajan her dakika sorsa da kasa açık kalmaz
        now[0] += 60
        svc.lookup(p.KasaLookupParams(host="ornek.com"))
    assert not svc.status().unlocked
    assert svc.lookup(p.KasaLookupParams(host="ornek.com")) == p.KasaLookupResult(locked=True, exists=None, names=[])


def test_bozuk_ana_dosya_yedekten_acilir(tmp_path, svc):
    import_items(svc, tmp_path, [login("A", "a.com", "u", SITE_SIFRE)])  # yazım: yedek = kurulum anı
    import_items(svc, tmp_path, [login("B", "b.com", "u", SITE_SIFRE)], "iki.json")
    svc.lock()
    raw = svc.path.read_bytes()
    svc.path.write_bytes(raw[: len(raw) // 3])  # kesik yazım / disk hatası
    st = svc.unlock(p.KasaUnlockParams(password=SAHTE))
    assert st.unlocked and st.recovered and st.entry_count == 1
    crypto.parse(svc.path.read_bytes())  # ana dosya sağlam yedekten yeniden yazıldı
    # yanlış parola bozuk dosyada "kurtarma" sanılmaz
    svc.lock()
    svc.path.write_bytes(b"{bozuk")
    with pytest.raises(ControlError) as e:
        svc.unlock(p.KasaUnlockParams(password="sahte-yanlis-parola"))
    assert e.value.code == "unauthorized"


def test_ana_ve_yedek_bozuksa_net_hata(svc):
    svc.lock()
    svc.path.write_bytes(b"\x00\x01")
    crypto.backup_path(svc.path).unlink(missing_ok=True)
    with pytest.raises(ControlError) as e:
        svc.unlock(p.KasaUnlockParams(password=SAHTE))
    assert e.value.code == "corrupt"


def test_bu_pcde_hatirla_ve_parola_degisince_gecersiz(tmp_path):
    s = make(tmp_path, protect=dpapi_protect, unprotect=dpapi_unprotect)
    s.setup(p.KasaSetupParams(password=SAHTE, grant=G(s, "setup")))
    s.lock()
    s.unlock(p.KasaUnlockParams(password=SAHTE, remember=True))
    assert s.status().remembered and SAHTE.encode() not in s.remember_path.read_bytes()
    s.lock()
    assert s.unlock_remembered(p.KasaGrantParams(grant=G(s, "unlock_remembered"))).unlocked
    yeni = SAHTE + "-yeni"
    s.change_password(p.KasaChangePasswordParams(old_password=SAHTE, new_password=yeni))
    assert not s.status().remembered  # parola değişince hatırlanan kilit silinir
    s.lock()
    with pytest.raises(ControlError):
        s.unlock_remembered(p.KasaGrantParams(grant=G(s, "unlock_remembered")))
    # eski parola ne ana dosyayı ne yedeği açar
    s.path.write_bytes(b"{bozuk")
    with pytest.raises(ControlError) as e:
        s.unlock(p.KasaUnlockParams(password=SAHTE))
    assert e.value.code == "unauthorized"
    assert s.unlock(p.KasaUnlockParams(password=yeni)).recovered


def test_parola_degistirme_yanlis_eski_parola(svc):
    with pytest.raises(ControlError) as e:
        svc.change_password(p.KasaChangePasswordParams(old_password="sahte-yanlis-parola", new_password=SAHTE + "x"))
    assert e.value.code == "unauthorized" and svc.status().unlocked


def test_baska_surec_parolayi_degistirirse_kilitlenir(tmp_path, svc):
    other = make(tmp_path)
    other.unlock(p.KasaUnlockParams(password=SAHTE))
    other.change_password(p.KasaChangePasswordParams(old_password=SAHTE, new_password=SAHTE + "-b"))
    with pytest.raises(ControlError) as e:
        svc.list(p.KasaListParams(grant=G(svc, "list")))
    assert e.value.code == "locked" and not svc.status().unlocked


def test_eszamanli_yazimlar_kayip_vermez(tmp_path, svc):
    other = make(tmp_path)
    other.unlock(p.KasaUnlockParams(password=SAHTE))
    errors: list[Exception] = []

    def work(s: KasaService, tag: str) -> None:
        for i in range(5):
            try:
                import_items(s, tmp_path, [login(f"{tag}{i}", f"{tag}{i}.com", "u", SITE_SIFRE)], f"{tag}{i}.json")
            except Exception as e:  # noqa: BLE001
                errors.append(e)

    ts = [threading.Thread(target=work, args=(s, t)) for s, t in ((svc, "a"), (other, "b"))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors
    assert svc.list(p.KasaListParams(grant=G(svc, "list"))).total == 10


# ---------------------------------------------------------------- içe aktarım

def test_bitwarden_json_iceaktarim_yinelenen_ve_tur_atlama(tmp_path, svc):
    items = [
        login("GitHub", "https://github.com/login", "sahte@ornek.invalid", SITE_SIFRE, totp="SAHTETOTP", notes="gizli not"),
        login("GitHub", "https://github.com/login", "sahte@ornek.invalid", SITE_SIFRE),  # yinelenen
        login("", "androidapp://com.ornek", "u", "x"),  # adsız + web dışı: geçersiz
        login("Şifresiz", "https://ornek.com", "u", ""),
        {"type": 3, "name": "Kart"},
        {"type": 2, "name": "Not"},
        "bozuk",
    ]
    r = import_items(svc, tmp_path, items)
    assert (r.added, r.duplicates, r.skipped_non_login, r.skipped_invalid, r.total) == (1, 1, 2, 3, 7)
    again = import_items(svc, tmp_path, items)
    assert again.added == 0 and again.duplicates == 2
    lst = svc.list(p.KasaListParams(grant=G(svc, "list")))
    e = lst.entries[0]
    assert (e.host, e.folder, e.has_totp, e.has_notes, e.approved) == ("github.com", "İş", True, True, False)
    dumped = lst.model_dump_json()
    assert SITE_SIFRE not in dumped and "SAHTETOTP" not in dumped and "gizli not" not in dumped


def test_bitwarden_sifreli_disa_aktarim_net_hata(tmp_path, svc):
    # Hesap-şifreli (account-restricted) dışa aktarım desteklenmez ve açıkça reddedilir.
    src_acc = tmp_path / "hesap-sifreli.json"
    src_acc.write_text(
        json.dumps({"encrypted": True, "encKeyValidation_DO_NOT_EDIT": "2.a", "items": []}),
        encoding="utf-8",
    )
    with pytest.raises(ControlError) as e_acc:
        svc.import_file(p.KasaImportParams(path=str(src_acc), grant=G(svc, "import", str(src_acc))))
    assert e_acc.value.code == "bad_request" and "hesap-şifreli" in e_acc.value.message

    # Parola korumalı şifreli dışa aktarım parola verilmeden net hata verir.
    src_pw = tmp_path / "parolali-sifreli.json"
    src_pw.write_text(
        json.dumps({"encrypted": True, "passwordProtected": True, "data": "2.x|y|z"}),
        encoding="utf-8",
    )
    with pytest.raises(ControlError) as e_pw:
        svc.import_file(p.KasaImportParams(path=str(src_pw), grant=G(svc, "import", str(src_pw))))
    assert e_pw.value.code == "bad_request" and "parola" in e_pw.value.message.lower()


def test_bitwarden_csv_virgul_satir_sonu_bom(tmp_path, svc):
    rows = ("folder,favorite,type,name,notes,fields,reprompt,login_uri,login_username,login_password,login_totp\r\n"
            f'İş,,login,"Ad, virgüllü","çok\nsatırlı not",,0,https://ornek.com.tr/x,kullanici,"{CSV_SIFRE.replace(chr(34), chr(34) * 2)}",\r\n'
            ",,note,Sadece not,metin,,0,,,,\r\n"
            ",,login,Boş,,,0,https://bos.com,u,,\r\n")
    src = tmp_path / "bw.csv"
    src.write_bytes(b"\xef\xbb\xbf" + rows.encode("utf-8"))
    r = svc.import_file(p.KasaImportParams(path=str(src), grant=G(svc, "import", str(src))))
    assert (r.added, r.skipped_non_login, r.skipped_invalid, r.total) == (1, 1, 1, 3)
    clip = FakeClip()
    svc._clipboard = clip
    e = svc.list(p.KasaListParams(query="virgüllü", grant=G(svc, "list"))).entries[0]
    assert e.name == "Ad, virgüllü" and e.host == "ornek.com.tr"
    svc.approve(p.KasaSiteParams(site=e.site, grant=G(svc, "approve", e.site)))
    svc.copy(p.KasaCopyParams(id=e.id, grant=G(svc, "copy", f"{e.id}:password")))
    assert clip.text == CSV_SIFRE


def test_csv_baslik_tanınmazsa_ve_bozuk_dosya(tmp_path, svc):
    src = tmp_path / "baska.csv"
    src.write_text("a,b,c\n1,2,3\n", encoding="utf-8")
    with pytest.raises(ControlError, match="başlık"):
        svc.import_file(p.KasaImportParams(path=str(src), grant=G(svc, "import", str(src))))
    src.write_text('{"items": [', encoding="utf-8")
    with pytest.raises(ControlError, match="JSON okunamadı"):
        svc.import_file(p.KasaImportParams(path=str(src), grant=G(svc, "import", str(src))))
    src.write_bytes(b"\xff\xfe\x00bozuk")
    with pytest.raises(ControlError, match="UTF-8"):
        svc.import_file(p.KasaImportParams(path=str(src), grant=G(svc, "import", str(src))))


def test_cok_buyuk_ve_cok_kayitli_iceaktarim(tmp_path, svc, monkeypatch):
    big = tmp_path / "buyuk.json"
    with open(big, "wb") as f:
        f.truncate(importer.MAX_IMPORT_BYTES + 1)
    with pytest.raises(ControlError, match="çok büyük"):
        svc.import_file(p.KasaImportParams(path=str(big), grant=G(svc, "import", str(big))))
    monkeypatch.setattr(importer, "MAX_ITEMS", 50)
    with pytest.raises(ControlError, match="çok fazla"):
        import_items(svc, tmp_path, [login(f"s{i}", f"s{i}.com", "u", "p") for i in range(51)])
    import_items(svc, tmp_path, [login(f"s{i}", f"s{i}.com", "u", "p") for i in range(40)])
    with pytest.raises(ControlError) as e:
        import_items(svc, tmp_path, [login(f"t{i}", f"t{i}.com", "u", "p") for i in range(20)], "b.json")
    assert e.value.code == "limit_reached" and svc.list(p.KasaListParams(grant=G(svc, "list"))).total == 40  # yarım yazım yok


def test_iceaktarim_yol_kurallari_ve_kaynak_silme(tmp_path, svc):
    with pytest.raises(ControlError) as e:
        svc.import_file(p.KasaImportParams(path="goreli.json", grant=G(svc, "import", "goreli.json")))
    assert e.value.code == "bad_request"
    with pytest.raises(ControlError) as e:
        svc.import_file(p.KasaImportParams(path=str(svc.path), grant=G(svc, "import", str(svc.path))))
    assert e.value.code == "forbidden_path"
    baska = tmp_path / "baska.txt"
    baska.write_text("dokunma", encoding="utf-8")
    with pytest.raises(ControlError):
        svc.delete_source(p.KasaPathParams(path=str(baska)))  # içe aktarım yokken silme yok
    import_items(svc, tmp_path, [login("A", "a.com", "u", SITE_SIFRE)])
    src = tmp_path / "indir" / "bw.json"
    assert svc.status().source_pending
    with pytest.raises(ControlError) as e:
        svc.delete_source(p.KasaPathParams(path=str(baska)))  # keyfi dosya silinemez
    assert e.value.code == "forbidden_path" and baska.exists()
    svc.delete_source(p.KasaPathParams(path=f'"{src}"'))
    assert not src.exists() and not svc.status().source_pending


# ---------------------------------------------------------------- onay ve pano

def test_site_onayi_kalici_ve_geri_alinabilir(tmp_path, svc):
    clip = FakeClip()
    svc._clipboard = clip
    import_items(svc, tmp_path, [login("Örnek", "https://ornek.com", "kullanici", SITE_SIFRE)])
    e = svc.list(p.KasaListParams(grant=G(svc, "list"))).entries[0]
    with pytest.raises(ControlError) as err:
        svc.copy(p.KasaCopyParams(id=e.id, grant=G(svc, "copy", f"{e.id}:password")))
    assert err.value.code == "approval_required" and clip.text is None
    assert svc.copy(p.KasaCopyParams(id=e.id, field="username", grant=G(svc, "copy", f"{e.id}:username"))).field == "username"  # kullanıcı adı onaysız
    svc.approve(p.KasaSiteParams(site="ornek.com", grant=G(svc, "approve", "ornek.com")))
    svc.lock()
    fresh = make(tmp_path, clip)
    fresh.unlock(p.KasaUnlockParams(password=SAHTE))
    res = fresh.copy(p.KasaCopyParams(id=e.id, grant=G(fresh, "copy", f"{e.id}:password")))  # onay kasada kalıcı
    assert res.site == "ornek.com" and clip.text == SITE_SIFRE and SITE_SIFRE not in res.model_dump_json()
    fresh._clear_clipboard_timer(clip.seq)  # süre doldu
    assert clip.text is None
    fresh.revoke(p.KasaSiteParams(site="ornek.com"))
    with pytest.raises(ControlError):
        fresh.copy(p.KasaCopyParams(id=e.id, grant=G(fresh, "copy", f"{e.id}:password")))
    with pytest.raises(ControlError) as err:
        fresh.approve(p.KasaSiteParams(site="kayitsiz.com", grant=G(fresh, "approve", "kayitsiz.com")))
    assert err.value.code == "not_found"


def test_pano_kullanici_baska_sey_kopyaladiysa_dokunulmaz_kilitte_silinir(tmp_path, svc):
    clip = FakeClip()
    svc._clipboard = clip
    import_items(svc, tmp_path, [login("Örnek", "ornek.com", "u", SITE_SIFRE)])
    svc.approve(p.KasaSiteParams(site="ornek.com", grant=G(svc, "approve", "ornek.com")))
    eid = svc.list(p.KasaListParams(grant=G(svc, "list"))).entries[0].id
    svc.copy(p.KasaCopyParams(id=eid, grant=G(svc, "copy", f"{eid}:password")))
    old = clip.seq
    clip.set_text("kullanicinin kendi metni")
    svc._clear_clipboard_timer(old)
    assert clip.text == "kullanicinin kendi metni"
    svc.copy(p.KasaCopyParams(id=eid, grant=G(svc, "copy", f"{eid}:password")))
    svc.lock()
    assert clip.text is None


def test_lookup_meta_ve_alt_alan_adi(tmp_path, svc):
    import_items(svc, tmp_path, [login("Hesabım", "https://accounts.ornek.com/x", "u", SITE_SIFRE)])
    r = svc.lookup(p.KasaLookupParams(host="ornek.com"))
    assert r == p.KasaLookupResult(locked=False, exists=True, names=["Hesabım"])
    assert svc.lookup(p.KasaLookupParams(host="ORNEK.com.")).exists
    assert not svc.lookup(p.KasaLookupParams(host="kotuornek.com")).exists


def test_kayit_silme_onay_da_kalkar(tmp_path, svc):
    import_items(svc, tmp_path, [login("A", "a.com", "u", SITE_SIFRE)])
    e = svc.list(p.KasaListParams(grant=G(svc, "list"))).entries[0]
    svc.approve(p.KasaSiteParams(site=e.site, grant=G(svc, "approve", e.site)))
    svc.delete(p.KasaEntryIdParams(id=e.id, grant=G(svc, "delete", e.id)))
    lst = svc.list(p.KasaListParams(grant=G(svc, "list")))
    assert lst.total == 0 and lst.approvals == []


# ---------------------------------------------------------------- yetki ve sızıntı

def test_salt_okuma_kapsami_yalniz_meta():
    kasa = {c for c in p.COMMANDS if c.startswith("kasa.")}
    assert kasa & auth.READ_COMMANDS == {"kasa.status", "kasa.lookup", "kasa.fill.request"}


def test_parametre_repr_parola_gostermez():
    assert SAHTE not in repr(p.KasaUnlockParams(password=SAHTE))
    assert SAHTE not in repr(p.KasaChangePasswordParams(old_password=SAHTE, new_password=SAHTE))


def _ws(client, token):
    ws = client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": "127.0.0.1:8770"})
    ws.__enter__()
    ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": token, "protocol_version": 1}}))
    assert ws.receive_json()["ok"] is True
    return ws


def test_sizinti_protokol_olay_log_ve_mcp(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    app = create_app(config.load_config(tmp_path, 8770), "t0k")
    app.state.hub.read_token = "oku"
    clip = FakeClip()
    svc: KasaService = app.state.kasa
    svc._clipboard_factory, svc._kdf_overrides = (lambda: clip), FAST
    src = tmp_path / "bw.json"
    src.write_text(bw_json([login("Örnek", "https://ornek.com", "u", SITE_SIFRE, notes="sahte gizli not")]),
                   encoding="utf-8")
    seen: list[str] = []
    with TestClient(app, base_url="http://127.0.0.1:8770") as client:
        ws = _ws(client, "t0k")
        n = [0]

        def call(cmd, data):
            n[0] += 1
            rid = str(n[0])
            ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
            while True:
                msg = ws.receive_json()
                seen.append(json.dumps(msg, ensure_ascii=False))
                if msg.get("id") in (rid, "0"):
                    return msg

        assert call("kasa.setup", {"password": SAHTE})["error"]["code"] == "confirm_required"  # K1
        assert call("kasa.setup", {"password": SAHTE, "grant": G(svc, "setup")})["ok"]
        assert call("kasa.unlock", {"password": "sahte-yanlis-parola"})["error"]["code"] == "unauthorized"
        assert call("kasa.unlock", {"password": "x" * 2000})["error"]["code"] == "bad_request"  # doğrulama: yankı yok
        assert call("kasa.unlock", {"password": SAHTE})["ok"]
        assert call("kasa.import", {"path": str(src)})["error"]["code"] == "confirm_required"  # O4
        assert call("kasa.import", {"path": str(src), "grant": G(svc, "import", str(src))})["ok"]
        assert call("kasa.list", {})["error"]["code"] == "confirm_required"  # O4: yazma token'ı dizini çıkaramaz
        entry = call("kasa.list", {"grant": G(svc, "list")})["data"]["entries"][0]
        cp = f"{entry['id']}:password"
        assert call("kasa.copy", {"id": entry["id"], "grant": G(svc, "copy", cp)})["error"]["code"] == "approval_required"
        assert call("kasa.approve", {"site": entry["site"]})["error"]["code"] == "confirm_required"  # K1
        assert call("kasa.approve", {"site": entry["site"], "grant": G(svc, "approve", entry["site"])})["ok"]
        assert call("kasa.copy", {"id": entry["id"]})["error"]["code"] == "confirm_required" and clip.text is None
        assert call("kasa.copy", {"id": entry["id"], "grant": G(svc, "copy", cp)})["ok"] and clip.text == SITE_SIFRE
        assert call("kasa.change_password", {"old_password": SAHTE, "new_password": SAHTE + "2"})["ok"]

        ro = _ws(client, "oku")
        for cmd, data in (("kasa.list", {}), ("kasa.copy", {"id": entry["id"]}), ("kasa.unlock", {"password": SAHTE})):
            ro.send_text(json.dumps({"v": 1, "id": "9", "cmd": cmd, "data": data}))
            assert ro.receive_json()["error"]["code"] == "unauthorized"
        ro.send_text(json.dumps({"v": 1, "id": "8", "cmd": "kasa.lookup", "data": {"host": "ornek.com"}}))
        while (msg := ro.receive_json()).get("id") != "8":
            pass
        assert msg["data"] == {"locked": False, "exists": True, "names": ["Örnek"]}

        sys.path.insert(0, str(ROOT / "tools"))
        import masa_mcp

        hub = app.state.hub

        def fake_call(cmd, data=None, timeout=5.0):
            assert cmd in auth.READ_COMMANDS
            return svc.lookup(p.KasaLookupParams(**(data or {}))).model_dump(mode="json")

        monkeypatch.setattr(masa_mcp, "daemon_call", fake_call)
        mcp_out = masa_mcp.tool_kasa_ara({"alan_adi": "ornek.com"})
        assert json.loads(mcp_out)["kayit_var"] is True
        call("kasa.lock", {})
        assert json.loads(masa_mcp.tool_kasa_ara({"alan_adi": "ornek.com"}))["kilitli"] is True
        ro.__exit__(None, None, None)
        ws.__exit__(None, None, None)
        del hub

    blob = "\n".join(seen) + "\n" + caplog.text + "\n" + mcp_out
    for secret in (SAHTE, SAHTE + "2", SITE_SIFRE, "sahte gizli not", "x" * 50):
        assert secret not in blob, secret
    kasa_dir = tmp_path / "data" / "kasa"
    for f in kasa_dir.iterdir():
        raw = f.read_bytes()
        assert SITE_SIFRE.encode() not in raw and SAHTE.encode("utf-8") not in raw


def test_kasa_git_ve_pakete_girmez(tmp_path):
    import subprocess

    for rel in ("data/kasa/kasa.masakasa", "daemon/kasa.masakasa", "x/kasa.masakasa.yedek", "y/kasa.dpapi"):
        ign = subprocess.run(["git", "check-ignore", "-q", rel], cwd=ROOT, capture_output=True)
        assert ign.returncode == 0, rel
    sys.path.insert(0, str(ROOT / "tools"))
    import iz_kapisi
    import paketle

    assert iz_kapisi._kasa_dosyasi("daemon/src/kasa.masakasa") and iz_kapisi._kasa_dosyasi("a\\kasa.dpapi ")
    assert iz_kapisi._kasa_dosyasi("x/kasa.masakasa.yedek") and not iz_kapisi._kasa_dosyasi("daemon/src/kasa.py")
    assert paketle._haric_mi(("daemon", "src"), "kasa.masakasa", ".masakasa")
    kok = tmp_path / "paket"
    (kok / "daemon" / "src").mkdir(parents=True)
    (kok / "daemon" / "src" / "kasa.masakasa").write_bytes(b"{}")
    kapi = iz_kapisi.tara([kok], kimlik=iz_kapisi.Kimlik(), izin=None, istisnalar=[])
    assert any(b.desen == "kimlik-kasa-dosyasi" for b in kapi.bulgular)



# ================================================================ denetim 1 düzeltme turu (regresyon)

def _two_sites(svc, tmp_path):
    import_items(svc, tmp_path, [login("Örnek", "https://accounts.ornek.com/x", "u", SITE_SIFRE),
                                 login("Kökbank", "https://kokbank.com", "u2", SITE_SIFRE + "b"),
                                 login("Banka A", "https://bankaa.com.tr", "u3", SITE_SIFRE + "c")])
    return {e.name: e for e in svc.list(p.KasaListParams(grant=G(svc, "list"))).entries}


def test_k1_hassas_komutlar_onay_belirteci_ister(tmp_path, svc):
    from masa_daemon.kasa.onay import GrantStore

    clip = FakeClip()
    svc._clipboard = clip
    e = _two_sites(svc, tmp_path)["Örnek"]
    no_grant = {
        "approve": lambda g=None: svc.approve(p.KasaSiteParams(site=e.site, grant=g)),
        "copy": lambda g=None: svc.copy(p.KasaCopyParams(id=e.id, field="username", grant=g)),
        "settings": lambda g=None: svc.settings(p.KasaSettingsParams(clipboard_seconds=120, grant=g)),
        "delete": lambda g=None: svc.delete(p.KasaEntryIdParams(id=e.id, grant=g)),
    }
    for name, fn in no_grant.items():
        with pytest.raises(ControlError) as err:
            fn()
        assert err.value.code == "confirm_required", name
        with pytest.raises(ControlError) as err:  # başka eylemin/hedefin belirteci geçmez
            fn(G(svc, "copy" if name != "copy" else "approve", e.site))
        assert err.value.code == "confirm_required", name
    assert clip.text is None and svc.status().clipboard_seconds == 20 and svc.list(p.KasaListParams(grant=G(svc, "list"))).total == 3
    g = G(svc, "approve", e.site)
    svc.approve(p.KasaSiteParams(site=e.site, grant=g))
    with pytest.raises(ControlError):  # tek kullanımlık
        svc.approve(p.KasaSiteParams(site=e.site, grant=g))
    g = G(svc, "settings", "-:120")
    with pytest.raises(ControlError):  # hedef ayar değerine bağlı: 120 için alınan onay 5 yazamaz
        svc.settings(p.KasaSettingsParams(clipboard_seconds=5, grant=g))
    now = [0.0]
    store = GrantStore(ttl_s=60, clock=lambda: now[0])
    tok = store.issue("copy", "x")
    now[0] = 61
    assert not store.consume("copy", "x", tok)  # süresi dolan belirteç
    assert not store.consume("copy", "x", None) and not store.consume("copy", "x", "")
    with pytest.raises(ValueError):
        store.issue("kasa.list", "")
    fresh = make(tmp_path / "yeni")  # kurulum ve hatırlanan kilit de onay ister
    with pytest.raises(ControlError) as err:
        fresh.setup(p.KasaSetupParams(password=SAHTE))
    assert err.value.code == "confirm_required" and not fresh.path.exists()
    with pytest.raises(ControlError) as err:
        svc.unlock_remembered(p.KasaGrantParams())
    assert err.value.code == "confirm_required"


def test_k1_ws_tam_token_zinciri_kirildi(tmp_path):
    """Denetim adv2 A: Origin'siz istemci + diskteki tam token: unlock_remembered/approve/copy/settings yürümez."""
    app = create_app(config.load_config(tmp_path, 8770), "t0k")
    clip = FakeClip()
    svc: KasaService = app.state.kasa
    svc._clipboard_factory, svc._kdf_overrides = (lambda: clip), FAST
    svc._protect, svc._unprotect = (lambda b: b"P" + b), (lambda b: b[1:])
    svc.setup(p.KasaSetupParams(password=SAHTE, grant=G(svc, "setup")))
    svc.lock()
    svc.unlock(p.KasaUnlockParams(password=SAHTE, remember=True))
    e = _two_sites(svc, tmp_path)["Kökbank"]
    svc.lock()
    with TestClient(app, base_url="http://127.0.0.1:8770") as client:
        ws = client.websocket_connect("/ws/control", headers={"host": "127.0.0.1:8770"})  # Origin yok
        ws.__enter__()
        ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": "t0k", "protocol_version": 1}}))
        assert ws.receive_json()["ok"]

        def call(i, cmd, data):
            ws.send_text(json.dumps({"v": 1, "id": str(i), "cmd": cmd, "data": data}))
            while (msg := ws.receive_json()).get("id") != str(i):
                pass
            return msg

        assert call(1, "kasa.unlock_remembered", {})["error"]["code"] == "confirm_required"
        assert not svc.status().unlocked
        svc.unlock_remembered(p.KasaGrantParams(grant=G(svc, "unlock_remembered")))  # kullanıcı açtı
        assert call(2, "kasa.approve", {"site": e.site})["error"]["code"] == "confirm_required"
        assert call(3, "kasa.copy", {"id": e.id})["error"]["code"] == "confirm_required"
        assert call(4, "kasa.settings", {"clipboard_seconds": 120, "idle_minutes": 240})["error"]["code"] == "confirm_required"
        assert call(5, "kasa.copy", {"id": e.id, "grant": "A" * 43})["error"]["code"] == "confirm_required"
        ws.__exit__(None, None, None)
    assert clip.text is None
    st = svc.status()
    assert (st.clipboard_seconds, st.idle_minutes) == (20, 15)


@pytest.mark.skipif(sys.platform != "win32", reason="isimli boru Windows")
def test_k1_boru_yalniz_dogrulanan_kabuga_belirtec_verir(tmp_path):
    import os
    import secrets as _s

    from masa_daemon.kasa.onay import GrantStore, ShellChannel, _image_path

    def ask(name: str, req: bytes) -> bytes:
        import time

        for i in range(40):  # tek örnekli boru iki istemci arasında kısa süre 'meşgul'; kabuk da aynı şekilde yeniden dener
            try:
                f = open(name, "r+b", buffering=0)  # noqa: SIM115
                break
            except OSError:
                if i == 39:
                    raise
                time.sleep(0.05)
        with f:
            f.write(req)
            return f.read(4096)

    store = GrantStore()
    me = os.path.normcase(os.path.realpath(_image_path(os.getpid())))  # venv python.exe başlatıcısı değil, gerçek süreç
    allowed = {"ok": True}
    seen: list = []

    def verify(exe):
        seen.append(exe)
        return allowed["ok"] and exe is not None and os.path.normcase(os.path.realpath(exe)) == me

    name = "\\\\.\\pipe\\masa-kasa-onay-test-" + _s.token_hex(6)
    ch = ShellChannel(store, tmp_path, 0, verify=verify, name=name)
    ch.start()
    try:
        assert ch.error is None
        reply = json.loads(ask(name, b'{"action": "copy", "target": "ab:password"}\n'))
        assert store.consume("copy", "ab:password", reply["grant"])
        assert json.loads(ask(name, b'{"action": "kasa.list", "target": ""}\n')) == {"error": "geçersiz istek"}
        assert json.loads(ask(name, b"bozuk\n")) == {"error": "geçersiz istek"}
        # aynı adla ikinci sunucu (boru gaspı/ikinci daemon) açılamaz: kanal yok, belirteç verilmez
        squat = ShellChannel(GrantStore(), tmp_path, 0, verify=lambda _e: True, name=name)
        squat.start()
        assert squat.error is not None
        # doğrulanmayan istemci (masa.exe olmayan süreç): hiçbir şey okunmadan kesilir
        allowed["ok"] = False
        try:
            out = ask(name, b'{"action": "copy", "target": "ab:password"}\n')
        except OSError:
            out = b""
        assert out == b"" and not store._items
        assert seen and seen[-1] and os.path.normcase(os.path.realpath(seen[-1])) == me  # PID → exe yolu doğru
    finally:
        ch.stop()


def test_k1_kabuk_exe_dogrulamasi(tmp_path):
    from masa_daemon.kasa.onay import product_name, shell_exe_ok

    root = tmp_path / "Masa kök"
    exe = root / "data" / "paket-target" / "release" / "masa.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")

    def masa(_p):
        return "Masa"

    assert shell_exe_ok(str(exe), root, read_product=masa)
    assert shell_exe_ok(str(exe.with_name("masa-yeni.exe")), root, read_product=masa)
    # 0.4.2: yeni ürün adı Purrdesk kabul; benzer ama farklı adlar reddedilir
    assert shell_exe_ok(str(exe), root, read_product=lambda _p: "Purrdesk")
    for sahte in ("purrdesk", "Purrdesk ", "Purrdesk2", "", None):
        assert not shell_exe_ok(str(exe), root, read_product=lambda _p, s=sahte: s), sahte
    assert not shell_exe_ok(str(exe), root, read_product=lambda _p: "Microsoft Windows Operating System")  # kopya powershell
    assert not shell_exe_ok(str(exe.with_name("powershell.exe")), root, read_product=masa)
    assert not shell_exe_ok(str(tmp_path / "masa.exe"), root, read_product=masa)  # kök dışı
    assert not shell_exe_ok(str(tmp_path / "Masa kök2" / "masa.exe"), root, read_product=masa)  # önek benzeri kök
    assert not shell_exe_ok(None, root)
    # denetim 2: kök altındaki HERHANGİ bir klasör değil, yalnız bilinen konumlar
    for bad in ("data/masa.exe", "data/kasa/masa.exe", "node_modules/x/masa.exe", ".claude/worktrees/w/masa.exe",
                "ui/masa.exe", "data/paket-target/masa.exe", "data/paket-target/release/deps/masa.exe"):
        f = root / bad
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"MZ")
        assert not shell_exe_ok(str(f), root, read_product=masa), bad
    kok_exe = root / "masa.exe"
    kok_exe.write_bytes(b"MZ")
    assert shell_exe_ok(str(kok_exe), root, read_product=masa)
    dev = root / "shell" / "src-tauri" / "target" / "debug" / "masa.exe"
    dev.parent.mkdir(parents=True)
    dev.write_bytes(b"MZ")
    assert shell_exe_ok(str(dev), root, read_product=masa)
    if sys.platform == "win32":
        assert product_name(sys.executable) not in ("Masa", "Purrdesk")
        assert not shell_exe_ok(sys.executable, Path(sys.executable).parents[2])


def test_o1_lookup_genel_sonek_reddedilir_etld1_eslesir(tmp_path, svc):
    from masa_daemon.kasa.alan_adi import registrable

    _two_sites(svc, tmp_path)
    for q in ("com", "tr", "com.tr", "co.uk", "github.io", "COM."):
        with pytest.raises(ControlError) as err:
            svc.lookup(p.KasaLookupParams(host=q))
        assert err.value.code == "bad_request", q
    assert svc.lookup(p.KasaLookupParams(host="ornek.com")).names == ["Örnek"]
    assert svc.lookup(p.KasaLookupParams(host="mail.ornek.com")).names == ["Örnek"]  # aynı eTLD+1
    assert svc.lookup(p.KasaLookupParams(host="bankaa.com.tr")).names == ["Banka A"]
    assert not svc.lookup(p.KasaLookupParams(host="baska.com.tr")).exists
    assert not svc.lookup(p.KasaLookupParams(host="kotuornek.com")).exists
    assert registrable("a.b.ornek.co.uk") == "ornek.co.uk" and registrable("x.y.github.io") == "y.github.io"
    assert registrable("bucket.s3.amazonaws.com") == "bucket.s3.amazonaws.com"
    assert registrable("192.168.1.1") == "192.168.1.1" and registrable("localhost") == "localhost"
    assert registrable("com") is None and registrable("gov.tr") is None
    # denetim 2: eksik genel ikinci düzey adlar ve özel sonekler dizin sızdırmasın
    assert registrable("name.tr") is None and registrable("dr.tr") is None and registrable("uk.com") is None
    assert registrable("a.b.uk.com") == "b.uk.com"


def test_o2_yazim_boyut_siniri_son_yazimi_kaybettirmez(tmp_path, svc, monkeypatch):
    import_items(svc, tmp_path, [login(f"A{i}", f"a{i}.com", "u", "s" * 2000) for i in range(20)])
    size = svc.path.stat().st_size
    monkeypatch.setattr(crypto, "MAX_FILE_BYTES", size + 1000)
    with pytest.raises(ControlError) as err:
        import_items(svc, tmp_path, [login(f"B{i}", f"b{i}.com", "u", "s" * 2000) for i in range(20)], "iki.json")
    assert err.value.code == "limit_reached"
    assert svc.list(p.KasaListParams(grant=G(svc, "list"))).total == 20  # dosya bozulmadı, açık kalmaya devam ediyor
    svc.lock()
    st = svc.unlock(p.KasaUnlockParams(password=SAHTE))
    assert st.entry_count == 20 and not st.recovered


class FlakyClip(FakeClip):
    def __init__(self) -> None:
        super().__init__()
        self.fail = 0

    def clear_if(self, seq: int) -> bool:
        from masa_daemon.kasa.winapi import ClipboardError

        if self.fail:
            self.fail -= 1
            raise ClipboardError("pano başka bir uygulamada açık")
        return super().clear_if(seq)


def test_o3_pano_silinemezse_yeniden_denenir_ve_cokmeden_sonra_silinir(tmp_path, svc):
    clip = FlakyClip()
    svc._clipboard = clip
    e = _two_sites(svc, tmp_path)["Kökbank"]
    svc.approve(p.KasaSiteParams(site=e.site, grant=G(svc, "approve", e.site)))
    svc.copy(p.KasaCopyParams(id=e.id, grant=G(svc, "copy", f"{e.id}:password")))
    assert svc.clip_pending_path.exists()
    clip.fail = 2
    svc.lock()  # kilitte silme başarısız: sıra korunur, yeniden deneme kurulur
    assert svc._clip_seq == clip.seq and clip.text is not None and svc._clip_timer is not None
    svc._clear_clipboard_timer(clip.seq)  # 1. yeniden deneme de başarısız
    assert svc._clip_seq == clip.seq and svc._clip_retry == 2
    svc._clear_clipboard_timer(clip.seq)  # 2. yeniden deneme başarılı
    assert clip.text is None and svc._clip_seq is None and not svc.clip_pending_path.exists()
    # daemon çöktü: işaret kaldı, yeni süreç açılışta (sıra numarası hâlâ bizimse) siler
    svc.unlock(p.KasaUnlockParams(password=SAHTE))
    svc.copy(p.KasaCopyParams(id=e.id, grant=G(svc, "copy", f"{e.id}:password")))
    svc._clip_timer.cancel()
    reborn = make(tmp_path, clip)
    reborn.clear_stale_clipboard()
    assert clip.text is None and not reborn.clip_pending_path.exists()
    # kullanıcı arada başka şey kopyaladıysa dokunulmaz
    svc._clip_seq = None
    svc.copy(p.KasaCopyParams(id=e.id, grant=G(svc, "copy", f"{e.id}:password")))
    svc._clip_timer.cancel()
    clip.set_text("kullanicinin metni")
    make(tmp_path, clip).clear_stale_clipboard()
    assert clip.text == "kullanicinin metni"


def test_d1_parola_degistirme_deneme_sayaci(svc):
    for _ in range(3):
        with pytest.raises(ControlError) as err:
            svc.change_password(p.KasaChangePasswordParams(old_password="sahte-yanlis-parola", new_password=SAHTE + "x"))
        assert err.value.code == "unauthorized"
    assert svc._attempts()[0] == 3
    with pytest.raises(ControlError) as err:  # gecikme: doğru parola bile beklemeli
        svc.change_password(p.KasaChangePasswordParams(old_password=SAHTE, new_password=SAHTE + "x"))
    assert err.value.code == "busy"
    svc.wall = lambda: 10**12
    svc.change_password(p.KasaChangePasswordParams(old_password=SAHTE, new_password=SAHTE + "x"))
    assert svc._attempts() == (0, 0.0)


def test_d2_geri_alinan_dosya_uyarilir(tmp_path, svc):
    eski = svc.path.read_bytes()
    e = _two_sites(svc, tmp_path)["Örnek"]
    svc.approve(p.KasaSiteParams(site=e.site, grant=G(svc, "approve", e.site)))
    svc.lock()
    svc.path.write_bytes(eski)  # aynı anahtarla şifreli eski kopya
    st = make(tmp_path).unlock(p.KasaUnlockParams(password=SAHTE))
    assert st.rollback and st.entry_count == 0
    svc.unlock(p.KasaUnlockParams(password=SAHTE))
    assert svc.status().rollback


def test_d3_zayif_kdf_acilista_guncellenir_ve_ust_sinir(tmp_path):
    weak = make(tmp_path)
    weak.setup(p.KasaSetupParams(password=SAHTE, grant=G(weak, "setup")))
    weak.lock()
    strong = KasaService(tmp_path, clipboard=FakeClip, kdf={"t": 2, "m_kib": 16384, "p": 1})
    strong.unlock(p.KasaUnlockParams(password=SAHTE))
    for path in (strong.path, crypto.backup_path(strong.path)):
        env = crypto.parse(path.read_bytes())
        assert (env.kdf.t, env.kdf.m_kib) == (2, 16384), path
    strong.lock()
    assert strong.unlock(p.KasaUnlockParams(password=SAHTE)).unlocked
    for bad in ({"t": 9}, {"m_kib": 512 * 1024}, {"p": 9}):
        obj = {"alg": "argon2id", "salt": "A" * 22 + "==", "t": 3, "m_kib": 65536, "p": 4, **bad}
        with pytest.raises(crypto.KasaFormatError):
            crypto.KdfParams.from_json(obj)


def test_d4_derin_json_ve_d5_bicim_ve_csv_siniri():
    import csv

    with pytest.raises(importer.ImportError_):
        importer.parse_json('{"items":' + "[" * 100_000)
    before = csv.field_size_limit()
    importer.parse_csv("name,login_uri,login_username,login_password\nA,a.com,u,p\n")
    assert csv.field_size_limit() == before
    good = json.loads(crypto.encrypt({"entries": []}, bytearray(32), crypto.KdfParams.new(**FAST), {}))
    good["version"] = True
    with pytest.raises(crypto.KasaFormatError):
        crypto.parse(json.dumps(good).encode())


def test_d5_yan_dosyalar_git_ve_pakete_girmez():
    import subprocess

    sys.path.insert(0, str(ROOT / "tools"))
    import iz_kapisi
    import paketle

    for name in (".kasa.masakasa.ab12.tmp", ".kasa.masakasa.ab12.yedek.tmp", "kasa.kilit", "kasa.nesil", "kasa.pano",
                 "kasa.denemeler", ".kasa.denemeler.ab12.tmp"):
        assert paketle._haric_mi(("daemon",), name, Path(name).suffix), name
        ign = subprocess.run(["git", "check-ignore", "-q", f"daemon/{name}"], cwd=ROOT, capture_output=True)
        assert ign.returncode == 0, name
    for name in (".kasa.masakasa.ab12.tmp", "kasa.kilit", "kasa.pano", "kasa.denemeler"):
        assert iz_kapisi._kasa_dosyasi(f"x/{name}"), name
    assert not paketle._haric_mi(("daemon", "src", "masa_daemon", "kasa"), "service.py", ".py")


def test_d6_oturum_kilidi_ve_uyku_kasayi_kilitler(svc):
    from masa_daemon.kasa import oturum

    assert oturum.reason_for(oturum.WM_WTSSESSION_CHANGE, oturum.WTS_SESSION_LOCK) == "oturum kilidi"
    assert oturum.reason_for(oturum.WM_POWERBROADCAST, oturum.PBT_APMSUSPEND) == "uyku"
    assert oturum.reason_for(oturum.WM_WTSSESSION_CHANGE, 0x8) is None  # kilit açma
    if sys.platform != "win32":
        return
    import ctypes

    w = oturum.SessionWatcher(lambda reason: svc.lock(reason=reason))
    w.start()
    try:
        assert w._hwnd
        u = ctypes.WinDLL("user32")
        u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        u.SendMessageW(w._hwnd, oturum.WM_WTSSESSION_CHANGE, oturum.WTS_SESSION_LOCK, 0)
        assert not svc.status().unlocked
    finally:
        w.stop()


def test_denetim2_kotu_niyetli_json_alanlari_ic_hata_vermez():
    """folders/id/folderId hashlenemez türde (liste/sözlük) ya da 'folders' liste değilken TypeError sızmaz."""
    from masa_daemon.kasa import importer as im

    login = {"password": "p", "uris": [{"uri": "https://a.com"}]}
    cases = [
        {"folders": [1, None, {"id": [1], "name": 2}], "items": [{"type": 1, "folderId": [1], "name": "n", "login": login}]},
        {"folders": {"a": 1}, "items": [{"type": 1, "folderId": {"x": 1}, "name": "n", "login": login}]},
        {"folders": "x", "items": [{"type": 1, "name": "n", "login": login}]},
    ]
    for obj in cases:
        r = im.parse_json(json.dumps(obj))
        assert len(r.entries) == 1 and r.entries[0]["folder"] == ""
    ok = im.parse_json(json.dumps({"folders": [{"id": "f1", "name": "Banka"}],
                                   "items": [{"type": 1, "folderId": "f1", "name": "n", "login": login}]}))
    assert ok.entries[0]["folder"] == "Banka"


# ---------------------------------------------------------------- O4: list/import kabuk belirteci (karar 26.11 23:15)

def test_o4_list_belirtecsiz_ve_yanlis_belirtecle_reddedilir(tmp_path, svc):
    import_items(svc, tmp_path, [login("Örnek", "https://ornek.com", "u", SITE_SIFRE)])
    for grant in (None, G(svc, "copy", ""), G(svc, "import", "")):  # eylem farklı: başka işin belirteci geçmez
        with pytest.raises(ControlError) as e:
            svc.list(p.KasaListParams(grant=grant))
        assert e.value.code == "confirm_required"
    g = G(svc, "list")
    assert svc.list(p.KasaListParams(grant=g)).total == 1
    with pytest.raises(ControlError):  # tek kullanımlık
        svc.list(p.KasaListParams(grant=g))


def test_o4_list_kilitliyken_belirteci_yakmaz(svc):
    svc.lock()
    g = G(svc, "list")
    with pytest.raises(ControlError) as e:
        svc.list(p.KasaListParams(grant=g))
    assert e.value.code == "locked"
    svc.unlock(p.KasaUnlockParams(password=SAHTE))
    assert svc.list(p.KasaListParams(grant=g)).total == 0  # kilit hatası belirteci tüketmedi


def test_o4_list_suresi_dolan_belirtec(tmp_path):
    now = [0.0]
    from masa_daemon.kasa.onay import GrantStore
    s = make(tmp_path, grants=GrantStore(ttl_s=60, clock=lambda: now[0]))
    s.setup(p.KasaSetupParams(password=SAHTE, grant=G(s, "setup")))
    g = G(s, "list")
    now[0] = 60.5
    with pytest.raises(ControlError) as e:
        s.list(p.KasaListParams(grant=g))
    assert e.value.code == "confirm_required"


def test_o4_import_belirteci_yola_bagli_turkce_bosluklu(tmp_path, svc):
    src = tmp_path / "İndirilenler klasörü" / "bw dışa aktarım.json"
    src.parent.mkdir()
    src.write_text(bw_json([login("Örnek", "https://ornek.com", "u", SITE_SIFRE)]), encoding="utf-8")
    baska = tmp_path / "baska.json"
    baska.write_text(bw_json([]), encoding="utf-8")
    for grant in (None, G(svc, "import", str(baska)), G(svc, "import", str(src).upper()), G(svc, "list")):
        with pytest.raises(ControlError) as e:
            svc.import_file(p.KasaImportParams(path=str(src), grant=grant))
        assert e.value.code == "confirm_required"
    assert svc.status().entry_count == 0  # reddedilen istek kayıt eklemedi
    g = G(svc, "import", str(src))
    assert svc.import_file(p.KasaImportParams(path=str(src), grant=g)).added == 1
    with pytest.raises(ControlError):  # aynı belirteçle ikinci içe aktarım yok
        svc.import_file(p.KasaImportParams(path=str(src), grant=g))


def test_o4_ayni_belirtecle_esz_zamanli_list_yalniz_biri_gecer(svc):
    g = G(svc, "list")
    sonuc: list[str] = []

    def dene() -> None:
        try:
            svc.list(p.KasaListParams(grant=g))
            sonuc.append("ok")
        except ControlError as e:
            sonuc.append(e.code)

    th = [threading.Thread(target=dene) for _ in range(8)]
    for t in th:
        t.start()
    for t in th:
        t.join()
    assert sonuc.count("ok") == 1 and sonuc.count("confirm_required") == 7


def test_o4_lookup_meta_yolu_belirtecsiz_calisir(tmp_path, svc):
    import_items(svc, tmp_path, [login("Örnek", "https://ornek.com", "u", SITE_SIFRE)])
    r = svc.lookup(p.KasaLookupParams(host="ornek.com"))
    assert r.exists and r.names == ["Örnek"]


def test_o4_boru_list_import_eylemleri_ve_uzun_yol(tmp_path):
    from masa_daemon.kasa.onay import GrantStore, ShellChannel
    store = GrantStore()
    ch = ShellChannel(store, tmp_path, 0, verify=lambda exe: True, name="kullanilmaz")
    r = ch.handle_request(json.dumps({"action": "list", "target": ""}).encode())
    assert store.consume("list", "", r["grant"])
    yol = "C:\\Kullanıcılar\\Ada Yılmaz\\" +"ç" * 900 + ".json"
    r = ch.handle_request(json.dumps({"action": "import", "target": yol}, ensure_ascii=False).encode())
    assert store.consume("import", yol, r["grant"])
    assert ch.handle_request(json.dumps({"action": "import", "target": "x" * 1025}).encode()) == {"error": "geçersiz istek"}
