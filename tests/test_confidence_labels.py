"""Sözlü güven gösterimi testleri. Ollama gerekmez (use_llm=False)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.models.schemas import MatchStatus, UnmatchedDocument  # noqa: E402
from src.ui import style  # noqa: E402
from src.ui.controller import EkleController  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402
from src.ui.widgets import match_tree  # noqa: E402
from src.ui.widgets.drawer import UnmatchedDrawer, _similar  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "test_workspace"
PETITION = WORKSPACE / "Dava_Dilekcesi_Taslak.docx"
CLIENT_DIR = WORKSPACE / "muvekkil_gelen_ham_dosyalar"
LABELS = {"Kesin", "Muhtemel", "Kontrol edin", "Onaylandı", "Elle seçildi", "Reddedildi"}


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """B2: arayüz paneli ayarları okunurken Qt, Windows'ta gerçek kayıt defteri anahtarını oluşturur/yazar.
    Testler gerçek depoya dokunmasın diye panelin ``QSettings``i geçici INI dosyasına yönlendirilir."""
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


@pytest.fixture(scope="module")
def workspace():
    if not PETITION.exists() or not CLIENT_DIR.exists():
        subprocess.run([sys.executable, "setup_test_env.py"], cwd=ROOT, check=True)
    return PETITION, CLIENT_DIR


@pytest.fixture()
def win(qapp, workspace, tmp_path):
    petition, client = workspace
    ctl = EkleController(use_llm=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = petition, client, tmp_path / "cikti"
    w = MainWindow(ctl, answer=lambda k, c: True, poll_ollama=False, show_summary=False)
    w.resize(1440, 900)
    w.show()
    w.run_analysis_sync()
    qapp.processEvents()
    yield w
    w.close()


def _match_items(win: MainWindow):
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        for j in range(top.childCount()):
            it = top.child(j)
            mid = it.data(0, match_tree.ROLE_MATCH)
            if mid:
                yield it, win.ctl.match_by_id(mid)


# ------------------------------------------------------------------ etiket mantığı
@pytest.mark.parametrize("conf,status,label,kind", [
    (95, MatchStatus.AUTO, "Kesin", "green"),
    (style.CONF_SURE, MatchStatus.AUTO, "Kesin", "green"),
    (style.CONF_SURE - 0.1, MatchStatus.AUTO, "Muhtemel", "amber"),
    (style.CONF_LIKELY, MatchStatus.AUTO, "Muhtemel", "amber"),
    (style.CONF_LIKELY - 0.1, MatchStatus.AUTO, "Kontrol edin", "red"),
    (20, MatchStatus.AUTO, "Kontrol edin", "red"),
    (50, MatchStatus.USER_CONFIRMED, "Onaylandı", "green"),
    (100, MatchStatus.MANUAL, "Elle seçildi", "blue"),
    (90, MatchStatus.USER_REJECTED, "Reddedildi", "gray"),
])
def test_verbal_badge(conf, status, label, kind):
    assert style.verbal_badge(conf, status) == (label, kind)
    assert "%" not in label


def test_help_text_describes_new_meaning():
    h = style.CONFIDENCE_HELP
    for part in ("Kesin: tek güçlü aday", "Muhtemel: göz atın", "Kontrol edin: yakın bir alternatif",
                 "Yerine Belge Seç"):
        assert part in h


@pytest.mark.parametrize("n,dat,abl,loc", [
    (1, "e", "den", "de"), (2, "ye", "den", "de"), (3, "e", "ten", "te"), (4, "e", "ten", "te"),
    (5, "e", "ten", "te"), (6, "ya", "dan", "da"), (7, "ye", "den", "de"), (8, "e", "den", "de"),
    (9, "a", "dan", "da"), (10, "a", "dan", "da"), (20, "ye", "den", "de"), (40, "a", "tan", "ta"),
    (12, "ye", "den", "de"),
])
def test_turkish_suffixes(n, dat, abl, loc):
    from src.ui.dialogs.replace_dialog import _locative

    assert style.annex_dative(n) == dat
    assert style.annex_ablative(n) == abl
    assert _locative(n) == loc


# ------------------------------------------------------------------ ağaç
def test_tree_shows_words_not_percent(win):
    items = list(_match_items(win))
    assert items
    seen = set()
    for it, m in items:
        text = it.text(match_tree.C_CONF)
        assert "%" not in text and text in LABELS, text
        seen.add(text)
        assert it.data(match_tree.C_CONF, match_tree.ROLE_KIND) in ("green", "amber", "red", "blue", "gray")
    assert seen & {"Kesin", "Muhtemel", "Kontrol edin"}


def test_tooltip_has_label_reason_and_evidence_score(win):
    it, m = next(iter(_match_items(win)))
    tip = it.toolTip(match_tree.C_CONF)
    label = it.text(match_tree.C_CONF)
    assert tip.startswith(label)
    assert m.rationale in tip
    assert re.search(r"Ayrıntılar: kanıt puanı %\d+", tip)
    assert f"%{m.confidence:.0f}" in tip
    # yüzde yalnız "kanıt puanı" ile birlikte geçer
    for line in tip.splitlines():
        if "%" in line and "Ayrıntılar" not in line:
            assert m.rationale in line or line.startswith("•"), line
    if m.evidence:
        assert "Dayanaklar" in tip and f"• {m.evidence[0].field}" in tip


def test_confirmed_and_manual_labels(win):
    ctl = win.ctl
    m = next(m for _, m in _match_items(win) if m.status == MatchStatus.AUTO)
    win.tree._set_status(m.id, MatchStatus.USER_CONFIRMED)
    QApplication.processEvents()
    win.tree.refresh()
    row = next(it for it, x in _match_items(win) if x.id == m.id)
    assert row.text(match_tree.C_CONF) == "Onaylandı"
    assert "%" not in row.text(match_tree.C_CONF)
    # elle yeni ek -> "Elle seçildi"
    u = next(x for x in ctl.matching.unmatched_documents if x.filename == "unutulan_konsimento_BL.pdf")
    win.add_unmatched(u, "Konşimento", "")
    row = next(it for it, x in _match_items(win) if x.status == MatchStatus.MANUAL)
    assert row.text(match_tree.C_CONF) == "Elle seçildi"
    assert "siz seçtiniz" in row.toolTip(match_tree.C_CONF)
    # reddedilen
    win.tree._set_status(m.id, MatchStatus.USER_REJECTED)
    QApplication.processEvents()
    win.tree.refresh()
    row = next(it for it, x in _match_items(win) if x.id == m.id)
    assert row.text(match_tree.C_CONF) == "Reddedildi"


def test_header_tooltip_and_card_hint(win):
    tip = win.tree.headerItem().toolTip(match_tree.C_CONF)
    assert style.CONFIDENCE_HELP in tip
    assert win.tree.headerItem().text(match_tree.C_CONF) == "Güven"
    hints = [w.text() for w in win.findChildren(type(win.empty)) if style.CONFIDENCE_HELP in w.text()]
    assert hints, "Ek Eşleştirme kartı açıklaması yeni anlamı içermeli"
    assert "%" not in hints[0]


def test_no_model_names_in_visible_texts(win):
    texts = [style.CONFIDENCE_HELP, win.tree.headerItem().toolTip(match_tree.C_CONF),
             win.export_panel.translate_info.text()]
    for t in texts:
        assert not re.search(r"ollama|qwen|llama|bge", t, re.I)


# ------------------------------------------------------------------ çekmece
def test_drawer_similarity_is_verbal(win):
    d = win.drawer
    for i in range(d.count()):
        top = d.tree.topLevelItem(i)
        assert "%" not in top.text(2)
        for j in range(top.childCount()):
            assert "%" not in top.child(j).text(2)
    u = UnmatchedDocument(document_id="x", best_candidate_annex=3, best_candidate_score=45)
    assert _similar(u, "—") == "EK-3'e benziyor"
    u6 = UnmatchedDocument(document_id="x", best_candidate_annex=6, best_candidate_score=80)
    assert _similar(u6, "—") == "EK-6'ya benziyor"
    weak = UnmatchedDocument(document_id="x", best_candidate_annex=3, best_candidate_score=10)
    assert _similar(weak, "açıkta") == "açıkta"
    assert _similar(UnmatchedDocument(document_id="x"), "—") == "—"


def test_drawer_in_window_uses_similar_wording(win):
    ctl = win.ctl
    u = next(x for x in ctl.matching.unmatched_documents if x.filename == "ofis_kira_sozlesmesi_alakasiz.pdf")
    u.best_candidate_annex, u.best_candidate_score = 4, 62
    win.drawer.refresh()
    top = next(win.drawer.tree.topLevelItem(i) for i in range(win.drawer.count())
               if win.drawer.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole + 2) == u.filename)
    assert top.text(2) == "EK-4'e benziyor"
