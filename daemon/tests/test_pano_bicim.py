"""Pano "Açık görevler": alıntı girdisi, kısa madde ve tablo birlikte; her açık iş tek görev (paket A)."""

import time

import pytest

from masa_daemon.vault import edits
from masa_daemon.vault.pano import is_closed, parse_pano, short_text

NOW = int(time.mktime((2026, 11, 24, 10, 0, 0, 0, 0, -1)) * 1000)
HEAD = "# Yönetim - devir\n## Açık görevler\n"
TABLE = "| Tarih | Proje | Görev | Yol | Model | Durum | Sonuç |\n|---|---|---|---|---|---|---|\n"


def parse(body: str):
    return parse_pano(HEAD + body + "## Biten görevler\n- eski\n", NOW)


def test_alinti_girdisi_tek_gorev_alt_ajanlar_ayrintida():
    body = (
        "> **24.11 08:10 (şef, Masa yeni tur):** Ada: tasarım seçilmedi → devam. Sıra: A, B, C.\n"
        ">   - A · `paket/kucuk-isler-a` · executor opus · `çalışıyor` 08:10\n"
        ">   - D · yalnız okuma · planner opus · `çalışıyor` 08:10 → `rapor.md`\n"
        ">   - B, C · `sırada`\n"
    )
    [t] = parse(body)
    assert (t.project, t.status, t.started, t.editable) == ("Masa yeni tur", "çalışıyor", "2026-11-24 08:10", False)
    assert t.title == "Ada: tasarım seçilmedi → devam"
    assert len(t.details) == 4 and t.details[1].startswith("A · paket/kucuk-isler-a")  # işaretler soyuldu
    assert all("`" not in d and "**" not in d for d in t.details)


@pytest.mark.parametrize("line", [
    "> **23.11 (şef-2) BİTTİ:** skill aday çıkarıcı düzeltildi, push.",
    "> **23.11 (şef-3) MÜHÜR 2:** Açık ajan YOK. Görüşme bitti.",
    "> **23.11 (şef, Masa):** `çalışıyor` denetim … **BİTTİ:** master push edildi.",
    "> **23.11 (şef, Masa):** `çalışıyor` denetim. MÜHÜR 18:52: Masa'da açık ajan yok",
    "> **23.11 (şef, Masa):** iş `bitti`",
    "> **23.11 (şef, Masa):** düz günlük notu, durum belirteci yok",
])
def test_alinti_kapali_ya_da_durumsuz_girdi_gorunmez(line):
    assert parse(line + "\n") == []


def test_alt_maddeler_bagimsiz_biri_acik_girdi_acik_baslik_kapanisi_ustun():
    body = ("> **24.11 08:10 (şef, Masa):** sıra A, D, U1\n"
            ">   - A · `çalışıyor` 08:10\n>   - D · `bitti` → rapor\n>   - U1 · `sırada`\n")
    [t] = parse(body)
    assert t.status == "çalışıyor"  # D'nin bitmesi A'yı kapatmaz
    assert parse("> **24.11 (şef, Masa):** iş\n>   - A · `bitti`\n>   - B · BİTTİ\n") == []
    assert parse("> **24.11 (şef, Masa) MÜHÜR:** açık ajan YOK\n> - YARIM: `çalışıyor` kalmış satır\n") == []


def test_alinti_kapanistan_sonra_yeniden_acilan_is_acik():
    [t] = parse("> **24.11 09:00 (şef, Masa):** teşhis BİTTİ; düzeltme `çalışıyor`, sonra `sırada` iş\n")
    assert t.status == "çalışıyor"  # sonraki açık belirteçlerden çalışan öne çıkar


def test_kucuk_harf_bitti_duz_metinde_kapatmaz_bekliyor_gorunur():
    [t] = parse("> **24.11 (şef, Masa tasarım):** `Ada seçimi bekliyor` (6/6 bitti, dış bağlantı yok)\n")
    assert t.status == "Ada seçimi bekliyor"


def test_proje_yazmayan_sef_girdisi_yonetime_duser_ve_bayat():
    [t] = parse("> **22.11 (şef-2):** `çalışıyor` havuz ölçümü\n")
    assert (t.project, t.status, t.title) == ("Yönetim", "bayat", "havuz ölçümü")


def test_kisa_madde_bicimi_ve_girintili_ayrinti():
    body = (
        "- [çalışıyor] Masa · açık görevler düzeltmesi · 24.11 08:10\n"
        "  - yazıcı: executor opus, dal paket/kucuk-isler-a\n"
        "  - denetçi: sırada\n"
        "- [bitti] Masa · biten iş · 23.11 20:00\n"
        "- [BİTTİ] Masa · büyük harf biten · 23.11 20:00\n"
        "- [x] Masa · işaretli · 23.11\n"
        "- [test bekliyor] Proje Alfa · modül testi\n"
        "- [[Bağlantı]] tablo dışı düz madde\n"
    )
    a, b = parse(body)
    assert (a.project, a.title, a.status, a.started) == ("Masa", "açık görevler düzeltmesi", "çalışıyor", "2026-11-24 08:10")
    assert a.details == ["yazıcı: executor opus, dal paket/kucuk-isler-a", "denetçi: sırada"]
    assert (b.project, b.title, b.status, b.started) == ("Proje Alfa", "modül testi", "test bekliyor", "~2026-11-24")  # taban: bölümdeki en yeni tarih


def test_tablo_ve_alinti_karisik_dosya_sirasi_korunur_kimlik_editle_ayni():
    body = (
        "> **24.11 08:10 (şef, Masa):** `çalışıyor` yeni iş\n"
        + TABLE
        + "| 2026-11-24 09:00 | Masa | tablo işi | y | m | çalışıyor | |\n"
        "| bozuk | satır |\n"
        "|---|\n"
        "> **24.11 09:30 (şef, Masa):** `sırada` sonraki iş\n"
        "| 2026-11-24 09:00 | Masa | ikinci tablo işi | y | m | birleştirme bitti: abc1234 | |\n"
    )
    tasks = parse(body)
    assert [t.title for t in tasks] == ["yeni iş", "tablo işi", "sonraki iş"]
    text = HEAD + body
    assert [tid for _, tid in edits.task_ids(text)] == [t.id for t in parse_pano(text, NOW) if t.editable]
    assert len({t.id for t in tasks}) == 3


@pytest.mark.parametrize("status,closed", [
    ("BİTTİ", True), ("bitti", True), ("Bitti (push)", True), ("İPTAL", True), ("mühürlendi", True),
    ("birleştirme bitti: toplu/119", True), ("(P) BİTTİ: origin/fix", True), ("DENETİM GEÇTİ, BİTTİ", True),
    ("(P) BİTTİ; (F) bekliyor", False), ("adım 1 bitti; adım 2 çalışıyor", False), ("tamam değil", False),
    ("Tamamlanıyor", False), ("ÇALIŞIYOR", False), ("test bekliyor", False), ("", False),
])
def test_tablo_durumu_kapali_mi(status, closed):
    assert is_closed(status) is closed


def test_uzun_tablo_hucresi_kisa_baslik_tam_metin_ayrintida():
    gorev = "(şef-2) ŞAHİN KARARLARI (22:30) + KUYRUK: " + "çok uzun açıklama " * 40 + "a1b2c3d"
    durum = "(a) çalışıyor (15:55); (b) " + "x" * 200
    [t] = parse(TABLE + f"| 2026-11-24 09:00 | Masa | {gorev} | y | m | {durum} | sonuç metni |\n")
    assert len(t.title) <= 110 and not t.title.startswith("(şef")
    assert len(t.status) <= 40 and t.status.startswith("(a) çalışıyor")
    assert t.details[0] == gorev and t.details[1].startswith("Durum: ") and t.details[2] == "Sonuç: sonuç metni"
    assert t.editable


def test_cok_uzun_paragraf_ve_cok_alt_madde_sinirli():
    para = "> **24.11 08:00 (şef, Masa):** `çalışıyor` " + "kelime " * 5000 + "\n"
    subs = "".join(f">   - alt {i} · `çalışıyor`\n" for i in range(100))
    [t] = parse(para + subs)
    assert len(t.title) <= 110 and len(t.details) == 30 and t.details[-1] == "… (+72 satır)"
    assert all(len(d) <= 1500 for d in t.details)


def test_bos_ve_eksik_bolum():
    assert parse("") == []
    assert parse_pano("# başka not\n", NOW) == []
    assert parse("> \n>\n   \n") == []


def test_kisa_baslik_commit_kimligini_atar():
    assert short_text("K1R tur 1/3 BİTTİ f45dbe9 (daemon 1358)")[0] == "K1R tur 1/3 BİTTİ (daemon 1358)"
    assert short_text("paket/p4-arayuz dalı")[0] == "paket/p4-arayuz dalı"  # yol içindeki sözcük kalır


def test_yil_dondurme_ileri_tarih_gecen_yil():
    [t] = parse_pano(HEAD + "> **30.12 (şef, Masa):** `sırada` yıl sonu\n", NOW)
    assert t.started == "2025-12-30"


# --- denetim 1 (paket A tur 1) ---

def test_nfd_baslik_da_bulunur_kimlik_edits_ile_ayni():
    import unicodedata
    text = unicodedata.normalize("NFD", HEAD) + TABLE + "| 2026-11-24 09:00 | Masa | iş | y | m | çalışıyor | |\n"
    tasks = parse_pano(text, NOW)
    assert [t.title for t in tasks] == ["iş"]
    assert [tid for _, tid in edits.task_ids(text)] == [t.id for t in tasks]


def test_tarihsiz_kisa_madde_bolumun_son_tarihiyle_eskir():
    body = "- [sırada] Masa · tarihsiz iş\n> **10.11 09:00 (şef, Masa):** `sırada` eski girdi\n"
    tarihsiz = [t for t in parse(body) if t.title == "tarihsiz iş"][0]
    assert tarihsiz.started == "~2026-11-10"
    assert parse("- [sırada] Masa · tek başına tarihsiz\n")[0].started is None  # taban yoksa None


def test_parantez_icinde_kesilmez_ve_yarim_parantez_kalmaz():
    assert short_text("P32 → master pushlı (birleştirici-4. tur, dal x) sonra tam test")[0] == \
        "P32 → master pushlı (birleştirici-4. tur, dal x) sonra tam test"
    long = "F3-1 son denetim YEŞİL ve birleştirme tamamlandı, kalanlar sırada " + "(" + "uzun açıklama " * 20 + ")"
    t, cut = short_text(long)
    assert cut and "(" not in t and t.endswith("…")


def test_ozel_yolu_gecen_ayrinti_satiri_yayinlanmaz():
    body = ("> **24.11 08:10 (şef, Masa):** `çalışıyor` iş\n"
            ">   - kaynak: ornek-vault/ozel/saglik.md\n>   - yedek: x\\.depolar\\y\n"
            ">   - ÖZEL/not\n>   - dal paket/ozel-degil · tamam\n")
    [t] = parse(body)
    assert t.details == ["dal paket/ozel-degil · tamam"]