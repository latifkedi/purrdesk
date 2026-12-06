"""v0.4 P4 ayrıştırıcı testleri: 13 kaynak rehberi + 5 yerel ayrıştırıcı + tüm uç noktalar (sentetik veri)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from masa_daemon.importer import ayristiricilar as parsers
from masa_daemon.importer import guvenlik as sec
from masa_daemon.importer import servis


def test_rehber_13_kaynak_tr_en_ve_oauth_yok() -> None:
    tr_sources = servis.load_sources("tr")
    en_sources = servis.load_sources("en")
    assert len(tr_sources) == 13
    assert len(en_sources) == 13
    assert [s["id"] for s in tr_sources] == [s["id"] for s in en_sources]

    parser_ids = {s["id"] for s in tr_sources if s["has_parser"]}
    assert parser_ids == {"bookmarks", "youtube", "linkedin", "telegram", "whatsapp"}

    for s in (*tr_sources, *en_sources):
        assert s["official_url"]
        assert s["expected_duration"]
        assert len(s["formats"]) >= 1
        assert len(s["steps"]) >= 3
        assert s["default_sensitivity"] in ("E3", "E4")
        if s["id"] in ("whatsapp", "telegram"):
            assert s["default_sensitivity"] == "E4"
            assert s["default_target_dir"] == "ozel"


def test_bookmarks_netscape_html_bom_crlf_emoji_ve_javascript_atlama(tmp_path: Path) -> None:
    html = (
        "\ufeff<!DOCTYPE NETSCAPE-Bookmark-file-1>\r\n"
        "<DL><p>\r\n"
        "  <DT><H3>Araştırma 📚</H3>\r\n"
        "  <DL><p>\r\n"
        "    <DT><A HREF=\"https://docs.example.org/rust\">Rust Rehberi</A>\r\n"
        "    <DT><A HREF=\"https://docs.example.org/python\">Python Notları</A>\r\n"
        "    <DT><A HREF=\"javascript:alert(1)\">Bookmarklet</A>\r\n"
        "  </DL><p>\r\n"
        "  <DT><H3>Araçlar</H3>\r\n"
        "  <DL><p>\r\n"
        "    <DT><A HREF=\"https://tools.example.com/app\">Yerel Araç</A>\r\n"
        "  </DL><p>\r\n"
        "</DL><p>\r\n"
    )
    fp = tmp_path / "bookmarks.html"
    fp.write_bytes(html.encode("utf-8"))

    out = parsers.parse_bookmarks(fp, lang="tr")
    assert out.sensitivity == "E3"
    assert out.target_dir == "03-kaynaklar"
    assert out.item_count == 3
    assert out.stats["skipped_non_http"] == 1
    assert "docs.example.org" in out.markdown_body
    assert "Araştırma 📚" in out.markdown_body
    assert "javascript:" not in out.markdown_body


def test_bookmarks_chrome_json_ve_bozuk_json(tmp_path: Path) -> None:
    chrome_doc = {
        "roots": {
            "bookmark_bar": {
                "name": "Bookmarks Bar",
                "type": "folder",
                "children": [
                    {"type": "url", "name": "Example Docs", "url": "https://docs.example.com/start"},
                    {
                        "type": "folder",
                        "name": "Dev",
                        "children": [
                            {"type": "url", "name": "Spec", "url": "https://spec.example.net/v1"},
                        ],
                    },
                ],
            }
        }
    }
    fp = tmp_path / "Bookmarks"
    fp.write_text(json.dumps(chrome_doc), encoding="utf-8")
    out = parsers.parse_bookmarks(fp, lang="en")
    assert out.item_count == 2
    assert "docs.example.com" in out.markdown_body
    assert "Bookmarks Bar / Dev" in out.markdown_body

    bad = tmp_path / "broken.json"
    bad.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(sec.ImporterError, match="JSON"):
        parsers.parse_bookmarks(bad, lang="en")


def test_youtube_json_ve_html_ve_zip(tmp_path: Path) -> None:
    yt_data = [
        {
            "title": "Watched Systems Programming Deep Dive 🚀",
            "subtitles": [{"name": "Tech Channel Alpha"}],
            "time": "2026-10-12T18:00:00Z",
        },
        {
            "title": "İzlediniz: Algoritma ve Veri Yapıları",
            "subtitles": [{"name": "Tech Channel Alpha"}],
            "time": "2026-11-05T09:15:00Z",
        },
        {
            "title": "Watched a video that has been removed",
            "time": "2026-11-06T09:15:00Z",
        },
        {
            "title": "Watched Sponsored Ad",
            "details": [{"name": "From Google Ads"}],
            "time": "2026-11-07T09:15:00Z",
        },
    ]
    jp = tmp_path / "watch-history.json"
    jp.write_text(json.dumps(yt_data), encoding="utf-8")
    out = parsers.parse_youtube(jp, lang="tr")
    assert out.sensitivity == "E3"
    assert out.item_count == 2
    assert out.stats["removed"] == 1
    assert out.stats["ads_filtered"] == 1
    assert "Tech Channel Alpha" in out.markdown_body
    assert "Sponsored Ad" not in out.markdown_body

    # HTML biçimi (Takeout HTML)
    yt_html = (
        '<div class="content-cell">Watched <a href="https://www.youtube.com/watch?v=1">Linear Algebra Basics</a>'
        '<br><a href="https://www.youtube.com/channel/UC1">Math Studio</a><br>2026-11-10</div>'
    )
    hp = tmp_path / "watch-history.html"
    hp.write_text(yt_html, encoding="utf-8")
    out_html = parsers.parse_youtube(hp, lang="en")
    assert out_html.item_count == 1
    assert "Math Studio" in out_html.markdown_body

    # ZIP içi Takeout
    zp = tmp_path / "takeout.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("Takeout/YouTube/history/watch-history.json", json.dumps(yt_data))
    out_zip = parsers.parse_youtube(zp, lang="en")
    assert out_zip.item_count == 2


def test_linkedin_zip_ve_tekil_csv_hassas_sutun_temizligi(tmp_path: Path) -> None:
    profile_csv = (
        "\ufeffFirst Name,Last Name,Headline,Industry,Email Address,Phone\r\n"
        "Alex,Tester,Software Engineer,Software Development,alex@example.com,000-000\r\n"
    )
    positions_csv = (
        "Notes: Exported by platform\r\n"
        "Company Name,Title,Started On,Finished On\r\n"
        "Northwind Labs,Backend Developer,Jan 2025,\r\n"
    )
    edu_csv = "School Name,Degree Name,Start Date,End Date\r\nExample University,BSc Computer Science,2022,2026\r\n"
    skills_csv = "Name\r\nPython\r\nTypeScript\r\nPython\r\n"

    zp = tmp_path / "linkedin.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("Profile.csv", profile_csv.encode("utf-8"))
        zf.writestr("Positions.csv", positions_csv.encode("utf-8"))
        zf.writestr("Education.csv", edu_csv.encode("utf-8"))
        zf.writestr("Skills.csv", skills_csv.encode("utf-8"))

    out = parsers.parse_linkedin(zp, lang="en")
    assert out.sensitivity == "E3"
    assert out.target_dir == "03-kaynaklar"
    assert "Software Engineer" in out.markdown_body
    assert "Northwind Labs" in out.markdown_body
    assert "Example University" in out.markdown_body
    assert "Python, TypeScript" in out.markdown_body
    assert "alex@example.com" not in out.markdown_body
    assert "000-000" not in out.markdown_body

    # Tekil CSV desteği
    single = tmp_path / "Skills.csv"
    single.write_text(skills_csv, encoding="utf-8")
    out_single = parsers.parse_linkedin(single, lang="tr")
    assert out_single.stats["skills"] == 2


def test_telegram_saved_messages_varsayilan_e4_ve_mesaj_icerigi_kapali(tmp_path: Path) -> None:
    tg = {
        "chats": {
            "list": [
                {
                    "id": 100,
                    "name": "Friend Chat",
                    "type": "personal_chat",
                    "messages": [
                        {"id": 1, "type": "message", "date": "2026-11-01T10:00:00", "from": "Jordan", "text": "THIRD_PARTY_SECRET_TEXT"},
                    ],
                },
                {
                    "id": 200,
                    "name": "Saved Messages",
                    "type": "saved_messages",
                    "messages": [
                        {"id": 2, "type": "service", "date": "2026-11-02T10:00:00", "text": ""},
                        {
                            "id": 3,
                            "type": "message",
                            "date": "2026-11-02T11:00:00",
                            "from": "Alex",
                            "text": [
                                "SAVED_PRIVATE_BODY_991 ",
                                {"type": "link", "text": "https://docs.example.org/guide"},
                                " #notlar 🚀",
                            ],
                        },
                    ],
                },
            ]
        }
    }
    fp = tmp_path / "result.json"
    fp.write_text(json.dumps(tg, ensure_ascii=False), encoding="utf-8")

    # Varsayılan: yalnız Saved Messages + yalnız istatistik (mesaj gövdesi YAZILMAZ)
    out = parsers.parse_telegram(fp, lang="tr")
    assert out.sensitivity == "E4"
    assert out.target_dir == "ozel"
    assert out.item_count == 1
    assert len(out.available_chats) == 2
    assert "docs.example.org" in out.markdown_body
    assert "#notlar" in out.markdown_body
    assert "SAVED_PRIVATE_BODY_991" not in out.markdown_body
    assert "THIRD_PARTY_SECRET_TEXT" not in out.markdown_body

    # Açık onaylı include_messages=True: yalnız Saved Messages alıntısı gelir, diğer sohbet asla gelmez
    out_inc = parsers.parse_telegram(fp, lang="en", include_messages=True)
    assert out_inc.sensitivity == "E4"
    assert "SAVED_PRIVATE_BODY_991" in out_inc.markdown_body
    assert "THIRD_PARTY_SECRET_TEXT" not in out_inc.markdown_body


def test_telegram_saved_messages_yoksa_secimsiz_mesaj_alintisi_reddedilir(tmp_path: Path) -> None:
    tg = {"chats": {"list": [
        {"id": 1, "name": "A", "messages": [{"id": 1, "type": "message", "date": "2026-11-01T10:00:00", "from": "X", "text": "UCUNCU_KISI_METNI"}]},
        {"id": 2, "name": "B", "messages": [{"id": 2, "type": "message", "date": "2026-11-01T10:00:00", "from": "Y", "text": "BASKA_SOHBET"}]},
    ]}}
    fp = tmp_path / "result.json"
    fp.write_text(json.dumps(tg), encoding="utf-8")
    with pytest.raises(sec.ImporterError):
        parsers.parse_telegram(fp, include_messages=True)
    out = parsers.parse_telegram(fp)  # yalnız istatistik kipi sürer
    assert "UCUNCU_KISI_METNI" not in out.markdown_body
    chosen = parsers.parse_telegram(fp, selected_chat="2", include_messages=True)
    assert "BASKA_SOHBET" in chosen.markdown_body and "UCUNCU_KISI_METNI" not in chosen.markdown_body


def test_whatsapp_coklu_tarih_bicimleri_ve_3_kisi_suzgeci(tmp_path: Path) -> None:
    wa = (
        "\ufeff15.11.2026 14:32 - Messages and calls are end-to-end encrypted.\r\n"
        "15.11.2026 14:33 - Alex: Kendi notum https://docs.example.org/a 🚀\r\n"
        "ikinci satır devamı\r\n"
        "11/16/26, 2:45\u202fPM - Jordan: UCUNCU_KISI_GIZLI_MESAJI https://other.example.net/x\r\n"
        "\u200e[17.11.2026, 09:10:05] Alex: <Medya dahil edilmedi>\r\n"
        "2026-11-18, 19:20 - Alex: Son kontrol satırı\r\n"
    )
    fp = tmp_path / "WhatsApp Chat with Jordan.txt"
    fp.write_bytes(wa.encode("utf-8"))

    # Gönderici seçilmeden include_messages=True REDDEDİLİR
    with pytest.raises(sec.ImporterError, match="gönderici"):
        parsers.parse_whatsapp(fp, lang="tr", include_messages=True)

    # Gönderici seçilmeden varsayılan: yalnız genel istatistik, hiçbir mesaj gövdesi yok
    out_stats = parsers.parse_whatsapp(fp, lang="tr")
    assert out_stats.sensitivity == "E4"
    assert out_stats.target_dir == "ozel"
    assert len(out_stats.available_senders) == 2
    assert "UCUNCU_KISI_GIZLI_MESAJI" not in out_stats.markdown_body
    assert "Kendi notum" not in out_stats.markdown_body

    # Kendi gönderici seçili + varsayılan (include_messages=False): 3. kişi hariç, yalnız istatistik + kendi alan adları
    out_own = parsers.parse_whatsapp(fp, lang="tr", selected_sender="Alex", include_messages=False)
    assert out_own.stats["included_messages"] == 3
    assert out_own.stats["excluded_third_party"] == 1
    assert "docs.example.org" in out_own.markdown_body
    assert "other.example.net" not in out_own.markdown_body
    assert "UCUNCU_KISI_GIZLI_MESAJI" not in out_own.markdown_body
    assert "Kendi notum" not in out_own.markdown_body

    # Kendi gönderici seçili + include_messages=True: yalnız Alex satırları; 3. kişi ASLA sızmaz
    out_own_inc = parsers.parse_whatsapp(fp, lang="en", selected_sender="Alex", include_messages=True)
    assert "Kendi notum" in out_own_inc.markdown_body
    assert "Son kontrol satırı" in out_own_inc.markdown_body
    assert "UCUNCU_KISI_GIZLI_MESAJI" not in out_own_inc.markdown_body


def test_kalan_8_kaynak_meta_onizleme(tmp_path: Path) -> None:
    zp = tmp_path / "spotify.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("Playlist1.json", b'{"playlists": []}')
        zf.writestr("YourLibrary.json", b'{"tracks": []}')

    out = parsers.parse_raw_archive_metadata(
        zp, "spotify", sensitivity="E3", target_dir="03-kaynaklar", lang="en"
    )
    assert out.sensitivity == "E3"
    assert out.item_count == 2
    assert ".json" in out.markdown_body
