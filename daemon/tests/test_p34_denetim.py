"""P34 bağımsız denetim: saldırgan (ters) testler."""

import os
import subprocess

import pytest

from masa_daemon import protocol as p
from masa_daemon.git import worktrees as wt
from masa_daemon.ws_control import ControlError

from test_p34 import (FakeDb, PROFILES, SEF, add_wt, git, junction, make_service, make_templates, repo, run,  # noqa: F401
                      wid)


def test_node_modules_icindeki_baglanti_hedefe_dokunmaz(repo, tmp_path):
    """Gerçek (bağlantı olmayan) node_modules içindeki junction: tarayıcı inmez, git de hedefi silmemeli."""
    w = add_wt(repo, "nm")
    gercek = tmp_path / "dis_klasor"
    (gercek / "alt").mkdir(parents=True)
    (gercek / "alt" / "veri.txt").write_text("kalmali", "utf-8")
    (w / "node_modules" / "pkg").mkdir(parents=True)
    junction(w / "node_modules" / "pkg" / "ln", gercek)
    svc, _ = make_service(repo)
    out = run(svc.remove(p.WorktreeRemoveParams(project_id="alfa", worktree_id=wid(repo, "paket/nm"))))
    assert out.removed
    assert (gercek / "alt" / "veri.txt").read_text("utf-8") == "kalmali"


def test_turkce_bosluklu_worktree_silinir(repo):
    w = add_wt(repo, "ş ü ğ", branch="paket/şü ğ".replace(" ", "-"))
    svc, _ = make_service(repo)
    col = wt.collect(repo)
    item = next(i for i in col.items if i.path.endswith("ş ü ğ"))
    out = run(svc.remove(p.WorktreeRemoveParams(project_id="alfa", worktree_id=item.id)))
    assert out.removed and not w.exists()


def test_ayrik_head_silinemez(repo):
    add_wt(repo, "d", detach=True)
    svc, _ = make_service(repo)
    item = next(i for i in wt.collect(repo).items if i.path.endswith("d") and not i.is_main)
    with pytest.raises(ControlError):
        run(svc.remove(p.WorktreeRemoveParams(project_id="alfa", worktree_id=item.id)))


def test_prunable_kayit_silme_reddi_ve_liste_cokmez(repo):
    w = add_wt(repo, "pr")
    import shutil
    shutil.rmtree(w)
    col = wt.collect(repo)
    item = next(i for i in col.items if i.branch == "paket/pr")
    assert item.prunable and item.missing
    svc, _ = make_service(repo)
    with pytest.raises(ControlError):
        run(svc.remove(p.WorktreeRemoveParams(project_id="alfa", worktree_id=item.id)))


def test_cikis_yolu_gecisi_ana_depo_disina_inmez(repo):
    svc, _ = make_service(repo)
    with pytest.raises(ControlError):
        run(svc.remove(p.WorktreeRemoveParams(project_id="alfa", worktree_id="....x")))


def test_bos_depo_ve_bare_depo_listesi_cokmez(tmp_path):
    bare = tmp_path / "b.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    col = wt.collect(bare)
    assert col is None or col.items == []


@pytest.mark.parametrize("bad", ["-p", "--dangerously-skip-permissions foo", "-"])
def test_sablon_istemi_tireyle_baslayamaz(tmp_path, bad):
    """claude $env:MASA_FIRST_PROMPT: tireyle başlayan değer claude'a bayrak olarak gider."""
    svc = make_templates(tmp_path)
    with pytest.raises(ControlError):
        run(svc.save(p.TemplateSaveParams(label="x", profile="claude-ilk", where="project", prompt=bad)))


def test_yer_tutucu_tireyle_baslayan_proje_adi_bayrak_olmaz(tmp_path):
    opened = []
    svc = make_templates(tmp_path, raw=[{**SEF, "prompt": "{proje}"}], opened=opened,
                         projects={"alfa": tmp_path / "--model"})
    with pytest.raises(ControlError):
        run(svc.launch(p.TemplateLaunchParams(template_id="sef-ac", project_id="alfa")))
    assert not opened


def test_ayni_kimlikli_kayitli_sablonlar_tekillesir(tmp_path):
    svc = make_templates(tmp_path)
    rec = {"id": "u-aa", "label": "a", "profile": "claude-ilk", "where": "project", "prompt": ""}
    svc.db.set_setting("launch_templates", [rec, {**rec, "label": "b"}])
    assert [t.id for t in svc.user_items()] == ["u-aa"]


def test_kabuk_ozel_karakterleri_oldugu_gibi_env_ile_gider(tmp_path):
    opened = []
    prompt = 'a & b | c %PATH% ^ "q" `x` $(calc) ; \'z\''
    svc = make_templates(tmp_path, raw=[{**SEF, "prompt": "ilk " + prompt}], opened=opened)
    run(svc.launch(p.TemplateLaunchParams(template_id="sef-ac", project_id="alfa")))
    assert opened[0][1]["MASA_FIRST_PROMPT"] == "ilk " + prompt  # argv/komut satırına girmez, yalnız env
