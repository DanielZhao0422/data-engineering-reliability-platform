"""Verify the build-free site boundaries and the approved evidence projection."""

import json
import re
from collections import Counter
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from project_quality import roster_names

SITE = Path(__file__).resolve().parents[1] / "site"
ROOT = SITE.parents[1]


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.ids = Counter()
        self.links = []
        self.refs = []
        self.feed(source)

    def handle_starttag(self, _tag, attributes):
        attrs = dict(attributes)
        if "id" in attrs:
            self.ids[attrs["id"]] += 1
        self.links.extend(attrs[key] for key in ("href", "src") if key in attrs)
        for key in ("aria-controls", "aria-labelledby", "for"):
            self.refs.extend(attrs.get(key, "").split())


def check_links(pages):
    for source, page in pages.items():
        assert all(count == 1 for count in page.ids.values()), source
        assert all(ref in page.ids for ref in page.refs), source
        for link in page.links:
            url = urlsplit(link)
            if url.scheme:
                assert url.scheme in {"https", "data"}, link
                continue
            assert not url.netloc and not url.path.startswith("/"), link
            target = (source.parent / url.path).resolve() if url.path else source
            if target.is_dir():
                target /= "index.html"
            assert target.is_relative_to(SITE) and target.is_file(), (source, link)
            if url.fragment:
                assert url.fragment in pages[target].ids, (source, link)


def check_quality():
    data = json.loads((SITE / "evidence" / "quality.json").read_text(encoding="utf-8"))
    assert set(data) == {"schema", "evidence", "series"}
    assert data["schema"] == 2 and data["evidence"] == "recorded-historical-grid"
    rows = data["series"]
    assert len(rows) == 10
    assert sum(row["expected"] for row in rows) == 86400
    assert sum(row["numeric"] for row in rows) == 86327
    assert sum(row["intervals"] for row in rows) == 29
    demo = (SITE / "demo" / "index.html").read_text(encoding="utf-8")
    assert {row["stationId"]: row["label"] for row in rows} == roster_names()
    for row in rows:
        assert set(row) == {"stationId", "label", "expected", "numeric", "intervals", "example"}
        assert row["expected"] == 8640
        missing = row["expected"] - row["numeric"]
        assert 0 <= row["intervals"] <= missing <= 8640
        table_row = (
            f'<th scope="row">{row["label"]}<small>USGS {row["stationId"]}</small></th>'
            f"<td>{row['numeric']:,}</td>"
            f"<td>{missing}</td><td>{row['intervals']}</td>"
        )
        assert table_row in demo, row["label"]
        gap = row["example"]
        assert (gap is None) == (missing == 0) == (row["intervals"] == 0)
        if gap:
            assert set(gap) == {"start", "end", "slots"}
            assert 1 <= gap["slots"] <= missing
            start = datetime.fromisoformat(gap["start"])
            end = datetime.fromisoformat(gap["end"])
            assert datetime.fromisoformat("2026-09-04T00:00Z") <= start < end
            assert end <= datetime.fromisoformat("2026-12-03T00:00Z")
            assert (end - start).total_seconds() == gap["slots"] * 900
            assert all(time.strftime("%Y-%m-%d %H:%M") in demo for time in (start, end))
    assert len(re.findall(r'<article class="scenario" data-scenario=', demo)) == 5
    assert demo.count('class="state-strip"') == 15
    assert "86,327 → 86,327" in demo and "86,327 → 86,367" in demo
    assert 86287 + 40 == sum(row["numeric"] for row in rows)


def luminance(hex_color):
    rgb = [int(hex_color[index : index + 2], 16) / 255 for index in (0, 2, 4)]
    linear = [
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in rgb
    ]
    return sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722)))


def main():
    files = [path for path in SITE.rglob("*") if path.is_file()]
    assert {path.relative_to(SITE).as_posix() for path in files} == {
        ".nojekyll",
        "assets/demo.mjs",
        "assets/site.css",
        "demo/index.html",
        "evidence/quality.json",
        "index.html",
        "methods/index.html",
    }
    html = {path: path.read_text(encoding="utf-8") for path in files if path.suffix == ".html"}
    check_links({path: Page(source) for path, source in html.items()})
    check_quality()
    css = (SITE / "assets" / "site.css").read_text(encoding="utf-8")
    colors = dict(re.findall(r"--([a-z-]+): #([a-f0-9]{6});", css), white="ffffff")
    for fore, back in [
        ("ink", "paper"),
        ("soft", "paper"),
        ("teal", "paper"),
        ("white", "teal"),
        ("night-ink", "night"),
        ("night-soft", "night"),
        ("amber", "amber-pale"),
        ("focus", "white"),
    ]:
        light, dark = sorted((luminance(colors[fore]), luminance(colors[back])), reverse=True)
        assert (light + 0.05) / (dark + 0.05) >= 4.5, (fore, back)
    combined = "\n".join(html.values())
    authority = (ROOT / "docs" / "engineering-evaluation.md").read_text(encoding="utf-8")
    for value in (
        "86,367",
        "86,327",
        "86,400",
        "910",
        "44,705,815",
        "99.9155%",
        "890",
        "24.983",
        "69.887",
        "3.891",
        "24,090",
    ):
        assert value in authority and value in combined, value
    for phrase in ("exit 124", "900 historical manifests", "zero business revisions"):
        assert phrase in combined.lower(), phrase
    for path in files:
        source = path.read_text(encoding="utf-8")
        assert not re.search(r"/var/tmp/|[A-Za-z]:\\Users\\|USGS-\d{8}|-----BEGIN ", source)
    size = sum(path.stat().st_size for path in files)
    assert size < 100 * 1024, size
    print(f"{len(files)} allowlisted site files, {size:,} uncompressed bytes")
    print("Links, accessible references, core contrast pairs, evidence and fallbacks passed")


if __name__ == "__main__":
    main()
