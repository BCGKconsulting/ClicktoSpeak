"""Okno „About / O programie” bez Tk: komplet pól w obu językach, odnośniki otwierają właściwe stałe (atrapa
przeglądarki), brak zdania ofertowego i marka wyłącznie w tym oknie."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from test_i18n import UI_MODULES, polish_ui_literals

import clicktospeak as A
import cts_about as AB
import cts_i18n as I18N

ROOT = Path(__file__).resolve().parents[1]
BRAND = re.compile(r"bcgk|business consulting", re.I)


@pytest.fixture
def opened(monkeypatch):
    urls: list[str] = []

    def fake_open(url, new=0, autoraise=True):
        urls.append(url)
        return True

    monkeypatch.setattr(AB.webbrowser, "open", fake_open)
    return urls


# ----------------------------------------------------------------------------- dane okna


def test_model_has_every_field_in_both_languages(ui_lang):
    info = AB.about_info()
    texts = AB.all_texts(info)
    assert all(isinstance(x, str) and x.strip() for x in texts)
    assert not [x for x in texts if x.startswith("about.")]  # brak tekstu = sam klucz
    assert info["name"] == "ClicktoSpeak" and "ClicktoSpeak" in info["title"]
    assert AB.__version__ in info["version"]
    assert [label for label, _ in info["rows"]] == [I18N.t("about.license_label"), I18N.t("about.author_label")]
    assert "MIT" in info["rows"][0][1] and "BCGK" in info["rows"][1][1]
    assert info["repo"][1] == AB.display_url(AB.REPO_URL)


def test_texts_follow_variant_a():
    expected = {
        "en": ("About ClicktoSpeak", "Version 1.0.1", "Built by Mateusz Kaczmarek · BCGK",
               "Notify me about what's new", "Close"),
        "pl": ("O programie ClicktoSpeak", "Wersja 1.0.1", "Zbudował Mateusz Kaczmarek · BCGK",
               "Powiadom mnie o nowościach", "Zamknij"),
    }
    for lang, (title, version, author, notify, close) in expected.items():
        I18N.set_language(lang)
        info = AB.about_info()
        assert (info["title"], info["version"], info["rows"][1][1], info["notify"], info["close"]) == \
            (title, version, author, notify, close)


def test_single_version_source():
    assert AB.__version__ == "1.0.1"
    assert AB.REPO_URL == "https://github.com/BCGKconsulting/ClicktoSpeak"
    assert AB.NOTIFY_URL == "https://bcgkconsulting.com/clicktospeak/#updates"
    assert AB.display_url("https://github.com/x/y") == "github.com/x/y"


# ----------------------------------------------------------------------------- odnośniki


def test_links_open_the_right_constant(opened, monkeypatch):
    assert AB.open_repo() and AB.open_notify()
    assert opened == [AB.REPO_URL, AB.NOTIFY_URL]
    monkeypatch.setattr(AB, "NOTIFY_URL", "https://example.com/form")  # podmiana adresu tylko w stałej
    AB.open_notify()
    assert opened[-1] == "https://example.com/form"


def test_browser_failure_does_not_raise(monkeypatch):
    def broken(url, new=0, autoraise=True):
        raise OSError("brak przeglądarki")

    monkeypatch.setattr(AB.webbrowser, "open", broken)
    assert AB.open_notify() is False
    monkeypatch.setattr(AB.webbrowser, "open", lambda url, new=0, autoraise=True: False)
    assert AB.open_repo() is False


def test_no_network_code_in_about():
    tree = ast.parse((ROOT / "cts_about.py").read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                for a in (n.names if isinstance(n, ast.Import) else [ast.alias(n.module or "")])}
    assert not imported & {"urllib", "requests", "http", "socket", "httpx"}


# ----------------------------------------------------------------------------- ton i marka


def test_no_sales_sentence_in_window(ui_lang):
    text = " ".join(AB.all_texts(AB.about_info())).casefold()
    for word in ("kontakt@", "team", "zespołu"):
        assert word not in text, word
    assert "@" not in text  # żadnego adresu e-mail


def test_brand_only_in_about_window():
    for lang in I18N.SUPPORTED:
        leaked = [k for k, v in I18N.STRINGS[lang].items() if BRAND.search(v) and not k.startswith("about.")]
        assert leaked == [], (lang, leaked)
    for name in UI_MODULES:  # okna wyniku, podglądu, ustawień i menu: bez nazwy firmy
        assert not BRAND.search((ROOT / name).read_text(encoding="utf-8")), name


def test_about_texts_go_through_i18n():
    src = (ROOT / "cts_about.py").read_text(encoding="utf-8")
    assert polish_ui_literals("cts_about.py", src) == []
    used = set(re.findall(r"""\bt\(\s*["']([a-z_]+\.[a-z0-9_]+)["']""", src))
    assert len(used) >= 10 and sorted(k for k in used if not I18N.has(k)) == []
    assert all(I18N.STRINGS["en"][k] != I18N.STRINGS["pl"][k] for k in used if k != "about.author_note")


# ----------------------------------------------------------------------------- jedno okno naraz


def test_show_about_reuses_one_window(monkeypatch):
    built = []

    class FakeWindow:
        def __init__(self, root, on_help=None):
            self.root, self.shown, self.on_help = root, 0, on_help
            built.append(self)

        def show(self):
            self.shown += 1

    monkeypatch.setattr(AB, "AboutWindow", FakeWindow)
    app = A.App.__new__(A.App)  # bez Tk i traya
    app.root, app._about_window = object(), None
    app.show_about()
    app.show_about()  # drugi klik w menu: podnosi istniejące okno
    assert len(built) == 1 and built[0].shown == 2 and built[0].root is app.root
    assert built[0].on_help == app.show_help  # odnośnik „Jak używać” w oknie About otwiera okno pomocy


def test_about_has_how_to_use_link_in_both_languages():
    expected = {"en": "How to use", "pl": "Jak używać"}
    for lang, text in expected.items():
        I18N.set_language(lang)
        info = AB.about_info()
        assert info["help"] == text and text in AB.all_texts(info)
