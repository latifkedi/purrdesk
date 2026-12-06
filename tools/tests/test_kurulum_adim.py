"""K2 kurulum durum günlüğü testleri: atomik yazım, yarıda kesilme, tekrar çalıştırma."""

from __future__ import annotations

import json
import os
import subprocess
import time
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import kurulum_adim as ka  # noqa: E402


@pytest.fixture
def yol(tmp_path: Path) -> Path:
    # Boşluk ve Türkçe karakter içeren yol (boşluklu, Türkçe kullanıcı klasörü)
    return tmp_path / "İsmail Şahin" / "Masa" / "data" / "kurulum" / "durum.json"


def test_sema_bos_tum_adimlari_bekliyor_ile_verir():
    d = ka.bos_durum()
    assert d["surum"] == ka.SEMA_SURUMU
    assert tuple(d["adimlar"]) == ka.ADIMLAR
    assert ka.ADIMLAR == (
        "dosyalar", "runtime", "venv", "bagimliliklar", "yapilandirma", "kisayollar",
        "claude", "agy", "skills", "hooklar", "statusline", "gorev",
    )
    for kayit in d["adimlar"].values():
        assert kayit == {"durum": "bekliyor", "parmak_izi": None, "zaman": None, "hata": None,
                         "olusturulanlar": [], "pid": None}


def test_atomik_yaz_gecici_dosya_birakmaz_ve_utf8(yol: Path):
    d = ka.bos_durum()
    d["adimlar"]["claude"]["hata"] = "ağ yok: İndirilemedi"
    ka.atomik_yaz(yol, d)
    assert [p.name for p in yol.parent.iterdir()] == ["durum.json"]
    okunan = json.loads(yol.read_text(encoding="utf-8"))
    assert okunan["adimlar"]["claude"]["hata"] == "ağ yok: İndirilemedi"
    assert okunan["guncelleme"]


def test_atomik_yaz_yazim_sirasinda_cokme_eski_dosyayi_korur(yol: Path, monkeypatch):
    ka.atomik_yaz(yol, ka.bos_durum())
    eski = yol.read_bytes()

    def patla(*_a, **_k):
        raise OSError("disk dolu")

    monkeypatch.setattr(ka.json, "dump", patla)
    with pytest.raises(OSError, match="disk dolu"):
        ka.atomik_yaz(yol, ka.bos_durum())
    assert yol.read_bytes() == eski
    assert [p.name for p in yol.parent.iterdir()] == ["durum.json"]


def test_bozuk_dosya_saklanir_ve_bos_baslanir(yol: Path):
    yol.parent.mkdir(parents=True)
    yol.write_text('{"surum": 1, "adimlar": {', encoding="utf-8")  # yarım yazılmış
    d = ka.oku(yol)
    assert d == ka.bos_durum()
    assert yol.with_name("durum.json.bozuk").is_file()


def test_bilinmeyen_alan_ve_durum_onarilir_bilinmeyen_adim_korunur(yol: Path):
    yol.parent.mkdir(parents=True)
    yol.write_text(json.dumps({"surum": 1, "adimlar": {
        "venv": {"durum": "garip", "olusturulanlar": "x"},
        "gelecek_adim": {"durum": "tamam"},
    }}), encoding="utf-8")
    d = ka.oku(yol)
    assert d["adimlar"]["venv"]["durum"] == "bekliyor"
    assert d["adimlar"]["venv"]["olusturulanlar"] == []
    assert d["adimlar"]["gelecek_adim"]["durum"] == "tamam"


def test_basarili_adim_tamam_ve_tekrar_calistirmada_atlanir(yol: Path):
    sayac = []
    assert ka.adim_calistir(yol, "venv", "iz1", lambda b: sayac.append(1)) == "tamam"
    assert ka.adim_calistir(yol, "venv", "iz1", lambda b: sayac.append(1)) == "tamam"
    assert sayac == [1]
    kayit = ka.oku(yol)["adimlar"]["venv"]
    assert kayit["durum"] == "tamam" and kayit["parmak_izi"] == "iz1" and kayit["pid"] is None


def test_parmak_izi_degisince_ya_da_dogrulama_bozulunca_yeniden_kosar(yol: Path):
    sayac = []
    ka.adim_calistir(yol, "venv", "iz1", lambda b: sayac.append(1))
    ka.adim_calistir(yol, "venv", "iz2", lambda b: sayac.append(2))
    ka.adim_calistir(yol, "venv", "iz2", lambda b: sayac.append(3), zaten_tamam=lambda: False)
    assert sayac == [1, 2, 3]


def test_hata_kaydedilir_cokmez(yol: Path):
    def bozuk(_b):
        raise RuntimeError("pip çıkış 1: cp314 wheel yok")

    assert ka.adim_calistir(yol, "bagimliliklar", "iz", bozuk) == "hata"
    kayit = ka.oku(yol)["adimlar"]["bagimliliklar"]
    assert kayit["durum"] == "hata"
    assert "cp314 wheel yok" in kayit["hata"]
    assert kayit["parmak_izi"] is None


def test_atlandi_nedeni_yazilir(yol: Path):
    def ag_yok(_b):
        raise ka.AdimAtlandi("ag-yok")

    assert ka.adim_calistir(yol, "claude", None, ag_yok) == "atlandi"
    assert ka.oku(yol)["adimlar"]["claude"]["hata"] == "ag-yok"


def test_bilinmeyen_adim_reddedilir(yol: Path):
    with pytest.raises(ValueError):
        ka.adim_calistir(yol, "yok-boyle", None, lambda b: None)


def test_yarida_kalan_suruyor_adimi_temizlenip_bastan_kosar(yol: Path, tmp_path: Path):
    """Süreç öldürüldü: 'suruyor' kaldı, pid ölü. Tekrar çalıştırma yarım işi temizler."""
    yarim = tmp_path / "yarim .venv"
    yarim.mkdir()
    d = ka.bos_durum()
    d["adimlar"]["venv"].update(durum="suruyor", pid=999_999_999, zaman=ka.simdi(),
                                olusturulanlar=[str(yarim)])
    ka.atomik_yaz(yol, d)

    temizlenen: list[list[str]] = []
    son = ka.adim_calistir(yol, "venv", "iz", lambda b: None, temizle=temizlenen.append)
    assert son == "tamam"
    assert temizlenen == [[str(yarim)]]
    assert ka.oku(yol)["adimlar"]["venv"]["olusturulanlar"] == []


def test_canli_surecteki_adim_mesgul(yol: Path):
    d = ka.bos_durum()
    d["adimlar"]["venv"].update(durum="suruyor", pid=os.getpid(), zaman=ka.simdi())
    ka.atomik_yaz(yol, d)
    with pytest.raises(ka.AdimMesgul):
        ka.adim_calistir(yol, "venv", "iz", lambda b: None)


def test_cok_eski_suruyor_kaydi_pid_yasasa_bile_yarim_sayilir(yol: Path):
    d = ka.bos_durum()
    d["adimlar"]["venv"].update(durum="suruyor", pid=os.getpid(), zaman="2020-01-01T00:00:00+00:00")
    ka.atomik_yaz(yol, d)
    assert ka.adim_calistir(yol, "venv", "iz", lambda b: None) == "tamam"


def test_olusturuldu_is_sirasinda_diske_yazilir(yol: Path):
    """Adım çalışırken çökme olursa yaratılanlar zaten kayıtlı olmalı."""
    gorulen = []

    def is_(b: ka.Baglam):
        b.olusturuldu("C:/x/.venv")
        b.olusturuldu("C:/x/.venv")  # tekrar eklenmez
        gorulen.append(ka.oku(yol)["adimlar"]["venv"])

    ka.adim_calistir(yol, "venv", "iz", is_)
    assert gorulen[0]["durum"] == "suruyor"
    assert gorulen[0]["olusturulanlar"] == ["C:/x/.venv"]
    assert ka.oku(yol)["adimlar"]["venv"]["olusturulanlar"] == ["C:/x/.venv"]


def test_gercek_surec_oldurulunce_tekrar_calistirma_tamamlar(yol: Path, tmp_path: Path):
    """Adımın ortasında süreç sert öldürülür (Görev Yöneticisi); ikinci çalıştırma tamamlar."""
    isaret = tmp_path / "olusan"
    betik = (
        "import sys, os; sys.path.insert(0, sys.argv[1]); import kurulum_adim as ka\n"
        "from pathlib import Path\n"
        "def is_(b):\n"
        "    p = Path(sys.argv[3]); b.olusturuldu(p); p.mkdir(); os._exit(9)\n"
        "ka.adim_calistir(Path(sys.argv[2]), 'venv', 'iz', is_)\n"
    )
    sonuc = subprocess.run([sys.executable, "-c", betik, str(Path(ka.__file__).parent), str(yol), str(isaret)],
                           timeout=60)
    assert sonuc.returncode == 9
    assert ka.oku(yol)["adimlar"]["venv"]["durum"] == "suruyor"
    assert isaret.is_dir()

    def temizle(yollar):
        for y in yollar:
            Path(y).rmdir()

    assert ka.adim_calistir(yol, "venv", "iz", lambda b: None, temizle=temizle) == "tamam"
    assert not isaret.exists()


def test_sil_kurulum_disina_dokunmaz(tmp_path: Path):
    kok = tmp_path / "Masa"
    ic = kok / ".venv"
    ic.mkdir(parents=True)
    dis = tmp_path / "vault"
    dis.mkdir()
    ka._sil([str(ic), str(dis), str(kok / ".." / "vault")], kok)
    assert not ic.exists()
    assert dis.is_dir()


def test_kur_eksik_dosyada_hata_kodu_ve_kayit(tmp_path: Path):
    hedef = tmp_path / "boş Masa"
    hedef.mkdir()
    assert ka.kur(hedef, "0.1.0") == 2
    d = ka.oku(ka.durum_yolu(hedef))
    assert d["adimlar"]["dosyalar"]["durum"] == "hata"
    assert "masa.exe" in d["adimlar"]["dosyalar"]["hata"]
    assert not (hedef / ka.ISARET_DOSYASI).exists()


def test_kur_runtime_yoksa_dosyalar_tamam_runtime_hata(tmp_path: Path):
    hedef = tmp_path / "Masa"
    (hedef / "daemon" / "src" / "masa_daemon").mkdir(parents=True)
    (hedef / "daemon" / "src" / "masa_daemon" / "__main__.py").write_text("", encoding="utf-8")
    (hedef / "masa.exe").write_bytes(b"MZ")
    (hedef / "masa.toml").write_text("", encoding="utf-8")
    assert ka.kur(hedef, "0.1.0") == 2
    d = ka.oku(ka.durum_yolu(hedef))
    assert d["adimlar"]["dosyalar"]["durum"] == "tamam"
    assert d["adimlar"]["runtime"]["durum"] == "hata"
    assert (hedef / ka.ISARET_DOSYASI).read_text(encoding="utf-8").startswith("masa 0.1.0")


def test_sil_kokun_kendisini_ustunu_ve_kacan_yolu_silmez(tmp_path: Path):
    kok = tmp_path / "Masa"
    (kok / ".venv").mkdir(parents=True)
    (kok / "masa.toml").write_text("", encoding="utf-8")
    ka._sil([str(kok), str(kok) + "\\", str(kok / "."), str(tmp_path), str(kok / ".venv" / ".." / "..")], kok)
    assert (kok / "masa.toml").is_file()
    assert (kok / ".venv").is_dir()
    assert tmp_path.is_dir()


def test_sil_junction_hedefini_izlemez(tmp_path: Path):
    kok = tmp_path / "Masa"
    kok.mkdir()
    dis = tmp_path / "gercek-claude"
    dis.mkdir()
    (dis / "ayar.json").write_text("{}", encoding="utf-8")
    bag = kok / "bag"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(bag), str(dis)], check=True, capture_output=True,
                   creationflags=0x08000000)
    ka._sil([str(bag)], kok)
    assert not bag.exists()
    assert (dis / "ayar.json").is_file()


def test_kilit_ikinci_kurulumu_reddeder_ve_birakir(tmp_path: Path):
    with ka.kurulum_kilidi(tmp_path):
        with pytest.raises(ka.KurulumSuruyor, match="zaten sürüyor"):
            with ka.kurulum_kilidi(tmp_path):
                pass
        icerik = json.loads((tmp_path / ka.KILIT_GORELI).read_text(encoding="utf-8"))
        assert icerik["pid"] == os.getpid()
        assert (icerik["olusturma"], icerik["exe"]) == ka.surec_kimligi(os.getpid())
    assert not (tmp_path / ka.KILIT_GORELI).exists()
    with ka.kurulum_kilidi(tmp_path):  # bırakılan kilit yeniden alınır
        pass


def test_bayat_ve_bos_kilit_alinir(tmp_path: Path):
    kilit = tmp_path / ka.KILIT_GORELI
    kilit.parent.mkdir(parents=True)
    for icerik in ("999999999", "", "bozuk"):
        kilit.write_text(icerik, encoding="ascii")
        with ka.kurulum_kilidi(tmp_path):
            assert json.loads(kilit.read_text(encoding="utf-8"))["pid"] == os.getpid()
        assert not kilit.exists()


def test_kur_baska_surecteki_kurulumda_3_doner(tmp_path: Path):
    """Gerçek ikinci süreç kilidi tutarken kur() adımlara dokunmadan 3 döner."""
    hedef = tmp_path / "Masa"
    hedef.mkdir()
    hazir = tmp_path / "hazir"
    betik = (
        "import sys, time; sys.path.insert(0, sys.argv[1]); import kurulum_adim as ka\n"
        "from pathlib import Path\n"
        "with ka.kurulum_kilidi(Path(sys.argv[2])):\n"
        "    Path(sys.argv[3]).write_text('1'); time.sleep(30)\n"
    )
    p = subprocess.Popen([sys.executable, "-c", betik, str(Path(ka.__file__).parent), str(hedef), str(hazir)])
    try:
        for _ in range(200):
            if hazir.exists():
                break
            time.sleep(0.05)
        assert hazir.exists()
        assert ka.kur(hedef, "0.1.0") == 3
        assert not ka.durum_yolu(hedef).exists()  # hiçbir adım koşmadı
    finally:
        p.kill()
        p.wait()
    assert ka.kur(hedef, "0.1.0") == 2  # sahibi öldü: bayat kilit alınır, eksik dosyada adım hatası


def _kilit_yaz(hedef: Path, **alan) -> Path:
    kilit = hedef / ka.KILIT_GORELI
    kilit.parent.mkdir(parents=True, exist_ok=True)
    olusturma, exe = ka.surec_kimligi(os.getpid())
    veri = {"pid": os.getpid(), "olusturma": olusturma, "exe": exe, "zaman": time.time()} | alan
    kilit.write_text(json.dumps(veri), encoding="utf-8")
    return kilit


def test_surec_kimligi_canli_ve_olu():
    olusturma, exe = ka.surec_kimligi(os.getpid())
    assert olusturma > 0 and exe.endswith(".exe")
    assert ka.surec_kimligi(999_999_999) is None


def test_kilit_sahibi_canli_ve_kimligi_tutuyorsa_mesgul(tmp_path: Path):
    _kilit_yaz(tmp_path)
    with pytest.raises(ka.KurulumSuruyor):
        with ka.kurulum_kilidi(tmp_path):
            pass


@pytest.mark.parametrize("alan", [
    {"olusturma": 1},            # PID yeniden kullanıldı: oluşturma zamanı farklı (ör. svchost'a geçmiş)
    {"exe": "svchost.exe"},      # PID başka programda
    {"zaman": 0},                # kilit SURUYOR_ZAMAN_ASIMI_SN'den eski
])
def test_pid_yeniden_kullanimi_ve_eski_kilit_bayat(tmp_path: Path, alan: dict):
    kilit = _kilit_yaz(tmp_path, **alan)
    with ka.kurulum_kilidi(tmp_path):
        assert json.loads(kilit.read_text(encoding="utf-8"))["olusturma"] == ka.surec_kimligi(os.getpid())[0]
    assert not kilit.exists()


def test_baska_canli_surecin_pidi_bayat_sayilir(tmp_path: Path):
    """Kilit sahibi ölmüş, PID'i gerçek başka bir süreç almış gibi: kimlik tutmaz → alınır."""
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        _kilit_yaz(tmp_path, pid=p.pid)  # bizim oluşturma zamanımız, onun PID'i
        with ka.kurulum_kilidi(tmp_path):
            pass
    finally:
        p.kill()
        p.wait()


def test_kos_kullanici_python_ve_pip_ortamini_temizler(monkeypatch, tmp_path: Path):
    """Dışarıdan PYTHONHOME/PYTHONPATH/PIP_USER/PYTHONUSERBASE gelse de alt süreç görmez; PYTHONPATH ek_env ile verilebilir."""
    for ad in ("PYTHONHOME", "PYTHONUSERBASE", "PIP_USER", "PIP_TARGET", "PYTHONPATH"):
        monkeypatch.setenv(ad, str(tmp_path / "yabanci"))
    cikti = tmp_path / "İsmail Şahin" / "env.json"
    cikti.parent.mkdir()
    kod = ("import json, os, sys; json.dump({k: v for k, v in os.environ.items() "
           "if k.upper().startswith(('PYTHON', 'PIP_'))}, open(sys.argv[1], 'w', encoding='utf-8'))")
    ka._kos([sys.executable, "-c", kod, str(cikti)], 60, PYTHONPATH="ozel-src")
    env = json.loads(cikti.read_text(encoding="utf-8"))
    assert env["PYTHONPATH"] == "ozel-src"
    assert env["PYTHONNOUSERSITE"] == "1"
    for ad in ("PYTHONHOME", "PYTHONUSERBASE", "PIP_USER", "PIP_TARGET"):
        assert ad not in env


def test_kos_python_ortami_allowlist(monkeypatch, tmp_path: Path):
    """Bulgu 6: yalnız bilinen 3 değil, tüm PYTHON*/PIP_*/VIRTUAL_ENV temizlenir (karışık harf dahil); bozuk değerler süreci çökertmez."""
    kirli = {"PYTHONWARNINGS": "error", "PYTHONHASHSEED": "bozuk", "PYTHONMALLOC": "bozuk", "PYTHON_CPU_COUNT": "bozuk",
             "PYTHONPLATLIBDIR": "yok_lib", "PYTHONUTF8": "0", "PYTHONINSPECT": "1", "PYTHONSTARTUP": str(tmp_path / "s.py"),
             "PyThOnBreakPoint": "x.y", "Pip_Index_Url": "http://yabanci", "VIRTUAL_ENV": str(tmp_path)}
    for k, v in kirli.items():
        monkeypatch.setenv(k, v)
    cikti = tmp_path / "env.json"
    kod = ("import json, os, sys; json.dump({'env': {k: v for k, v in os.environ.items() if k.upper().startswith(('PYTHON', 'PIP_', 'VIRTUAL_ENV'))},"
           " 'utf8': sys.flags.utf8_mode, 'safe': sys.flags.safe_path, 'platlib': sys.platlibdir, 'cwd': os.getcwd()},"
           " open(sys.argv[1], 'w', encoding='utf-8'))")
    ka._kos([sys.executable, "-c", kod, str(cikti)], 60)
    d = json.loads(cikti.read_text(encoding="utf-8"))
    assert d["env"] == {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONNOUSERSITE": "1", "PYTHONSAFEPATH": "1"}
    assert d["utf8"] == 1 and d["safe"] is True and d["platlib"] != "yok_lib"
    assert os.path.normcase(d["cwd"]) == os.path.normcase(str(Path(sys.executable).parent))


@pytest.mark.parametrize("komut", [["-c", "import json"], ["-I", "-m", "pip", "--version"]])
def test_kos_cwd_golge_modul_calismaz(monkeypatch, tmp_path: Path, komut: list[str]):
    """Bulgu 7: kurulumcunun çalıştığı klasördeki pip.py/json.py gölge modülü yürütülmez (PYTHONSAFEPATH/-I + güvenli cwd)."""
    golge = tmp_path / "İndirilenler"
    golge.mkdir()
    for ad in ("pip.py", "json.py"):  # json: her Python kurulumunda olan stdlib modülü
        (golge / ad).write_text("import sys; sys.stderr.write('ELE_GECIRILDI'); sys.exit(42)\n", encoding="utf-8")
    monkeypatch.chdir(golge)
    # kontrol: korumasız çağrı gölge modülü gerçekten yükler (test anlamlı)
    korumasiz = subprocess.run([sys.executable, "-c", "import json"], cwd=golge, capture_output=True, text=True,
                               env={k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")})
    assert korumasiz.returncode == 42
    ka._kos([sys.executable, *komut], 120)  # gölge yüklenseydi çıkış 42 -> RuntimeError
