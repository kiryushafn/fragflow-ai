from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "site"
WORKFLOW = ROOT / ".github" / "workflows" / "pages.yml"
BOT_URL = "https://t.me/fragflow_ai_bot"


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = {name: value or "" for name, value in attrs}
        self.tags.append((tag, data))
        if data.get("id"):
            self.ids.add(data["id"])
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data


def _parse() -> _PageParser:
    parser = _PageParser()
    parser.feed((SITE / "index.html").read_text(encoding="utf-8"))
    return parser


def test_landing_files_exist() -> None:
    for name in ("index.html", "styles.css", "app.js", "favicon.svg", ".nojekyll"):
        assert (SITE / name).is_file(), f"нет файла site/{name}"


def test_landing_is_self_contained_and_has_bot_link() -> None:
    html = (SITE / "index.html").read_text(encoding="utf-8")
    page = _parse()
    assert "FRAGFLOW AI" in page.title

    assert any(tag == "meta" and d.get("name") == "description" and d.get("content") for tag, d in page.tags)
    assert any(tag == "meta" and d.get("property") == "og:title" for tag, d in page.tags)
    assert any(tag == "html" and d.get("lang") == "ru" for tag, d in page.tags)

    # Лендинг на GitHub Pages не должен зависеть от CDN и трекеров.
    external = []
    for tag, data in page.tags:
        for attr in ("src", "href"):
            value = data.get(attr, "")
            if not value:
                continue
            if tag == "a" and attr == "href":
                continue
            parsed = urlparse(value)
            if parsed.scheme in ("http", "https") or value.startswith("//"):
                external.append((tag, attr, value))
    assert external == []

    # Все локальные ассеты и якоря существуют.
    for tag, data in page.tags:
        for attr in ("src", "href"):
            value = data.get(attr, "")
            if not value or urlparse(value).scheme:
                continue
            if value.startswith("#"):
                assert value[1:] in page.ids, f"битый якорь {value}"
            else:
                assert (SITE / value.split("?")[0]).is_file(), f"нет локального файла {value}"

    links = [d.get("href", "") for tag, d in page.tags if tag == "a"]
    assert links.count(BOT_URL) >= 2
    assert "Mini App" in html
    # Про kill/headshot страница говорит только то, что распознавания нет.
    assert "Распознавания kill/headshot нет" in html
    assert len(re.findall(r"kill", html, re.IGNORECASE)) == 1
    assert len(re.findall(r"headshot", html, re.IGNORECASE)) == 1


def test_pages_workflow_deploys_site_directory() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "actions/configure-pages" in text
    assert "actions/upload-pages-artifact" in text
    assert "actions/deploy-pages" in text
    assert re.search(r"^\s*path:\s*site\s*$", text, re.MULTILINE)
    assert "pages: write" in text
    assert "id-token: write" in text
