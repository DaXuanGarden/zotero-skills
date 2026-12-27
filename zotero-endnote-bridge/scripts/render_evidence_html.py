#!/usr/bin/env python3
"""Render a reviewed Markdown report as a standalone, link-free HTML reader."""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import re
import subprocess
import tempfile

try:
    from bs4 import BeautifulSoup
except ImportError:
    raise SystemExit("HTML export requires beautifulsoup4. Install it with python3 -m pip install beautifulsoup4.")


STYLESHEET = Path(__file__).resolve().parents[1] / "assets" / "evidence-reader.css"
YEAR = r"(?:19|20)\d{2}[a-z]?"
NAME = r"(?:(?:de|van|von|der|di|da) ){0,3}[A-ZÀ-Þ][\w’'‐-]*"
AUTHOR = rf"{NAME}(?: et al\.| (?:and|&|与) {NAME}| Consortium)?"
REFERENCE_ID = re.compile(r"R\d{3,}")
CITE_COLUMNS = {"作者年份", "检索词", "作者与年份", "search terms", "endnote search terms",
                "copy_ready_citation", "search_tokens", "author–year", "author-year"}
ID_COLUMNS = {"pmid", "doi", "pmcid", "原编号", "zotero key"}


def citation_pattern(handoff: dict, soup) -> re.Pattern:
    # Plain Discussion citations and split narrative citations often have no link.
    phrases = {
        a.get_text(strip=True) for a in soup.find_all("a", href=re.compile(r"^#r\d+$", re.I))
        if re.search(r"[^\d\s]", a.get_text()) and re.search(YEAR, a.get_text())
    }
    for placement in handoff.get("placements", []):
        phrase = (placement.get("copy_ready_citation") or "").strip()
        if phrase and not re.fullmatch(r"\(?\d+\)?", phrase):
            phrases.add(phrase)
            if phrase.startswith("(") and phrase.endswith(")") and re.search(YEAR, phrase):
                phrases.add(phrase[1:-1])
    for record in handoff.get("records", []):
        entry = record.get("bibliography", {})
        author = entry.get("first_author")
        year = entry.get("year")
        if author:
            phrases.add(f"{author} 等")
            if year:
                phrases.update([f"{author} {year}", f"{author}, {year}",
                                f"{author} 等（{year}）", f"{author} 等 {year}"])

    patterns = [
        r"(?P<identifier>(?<![A-Za-z0-9-])R\d{3,}(?![A-Za-z0-9])|(?:PMID|PMC|PubMed)[:： ]*\d{5,}"
        r"|第 ?\d+(?:、\d+)* ?号原引文"
        r"|10\.\d{4,9}/[-._;()/:A-Za-z0-9]+[\w)])",
        *map(re.escape, sorted(phrases, key=len, reverse=True)),
        rf"\({AUTHOR},? {YEAR}(?:[,;] {AUTHOR},? {YEAR})*\)",
        rf"{AUTHOR} (?:\({YEAR}\)|\({YEAR}(?=,))",
        rf"{AUTHOR}, {YEAR}|{NAME} 与 {NAME} {YEAR}|{NAME} et al\.",
        r"\[\d+(?:\s*[,–-]\s*\d+)*\]",
    ]
    return re.compile("|".join(patterns))


def citation_mark(soup, identifier=False):
    mark = soup.new_tag("mark")
    mark["class"] = ["citation", "identifier"] if identifier else ["citation"]
    return mark


def remove_navigation(soup):
    for paragraph in soup.find_all("p"):
        if not paragraph.get_text(strip=True):
            paragraph.decompose()
            continue
        links = paragraph.find_all("a", href=True)
        if not links:
            continue
        # Drop standalone navigation rows, retaining linked sources and citations.
        outside = "".join(str(s) for s in paragraph.strings if not s.find_parent("a"))
        if outside.strip(" \n\t　·|•/") or any(
            re.search(r"^(?:https?://|#r(?:ef[-_]?)?\d+)", link["href"], re.I) for link in links
        ):
            continue
        if any(link["href"].startswith("#") for link in links):
            paragraph.decompose()

    for link in soup.find_all("a"):
        url = link.get("href", "")
        label = link.get_text(strip=True)
        if label and re.match(r"https?://", url, re.I):
            identifier = bool(re.search(r"doi\.org/|pubmed\.", url) or label == "PMC")
            link.wrap(citation_mark(soup, identifier))
        elif label and re.fullmatch(r"#r\d+", url, re.I) and not REFERENCE_ID.fullmatch(label):
            # Leave author/year strings together with their surrounding punctuation.
            if re.fullmatch(YEAR, label) or not re.search(YEAR, label):
                link.wrap(citation_mark(soup))
        link.unwrap()
    soup.smooth()


def format_tables(soup):
    for table in soup.find_all("table"):
        table.wrap(soup.new_tag("div", attrs={"class": "table-scroll", "tabindex": "0"}))
        headers = [th.get_text(strip=True).lower() for th in table.find_all("th")]
        if len(headers) >= 6:
            table["class"] = ["wide"]
        for row in table.select("tbody tr"):
            for header, cell in zip(headers, row.find_all("td", recursive=False)):
                if header not in CITE_COLUMNS | ID_COLUMNS:
                    continue
                if header in {"doi", "pmid"}:
                    cell["class"] = [header]
                if cell.find("mark") or cell.get_text(strip=True) in {"", "—", "-", "NA"}:
                    continue
                mark = citation_mark(soup, header in ID_COLUMNS)
                for child in list(cell.contents):
                    mark.append(child.extract())
                cell.append(mark)


def format_references(soup):
    for heading in soup.find_all(["h3", "h4", "h5"]):
        if not REFERENCE_ID.fullmatch(heading.get_text(strip=True)):
            continue
        body = heading.find_next_sibling()
        if body and body.name == "p":
            article = heading.wrap(soup.new_tag("article", attrs={"class": "reference"}))
            article.append(body.extract())
            # The first line holds the citation. Further lines contain audit notes.
            first_break = body.find("br", recursive=False)
            if first_break:
                entry = soup.new_tag("span", attrs={"class": "entry"})
                for child in list(body.contents):
                    if child is first_break:
                        break
                    entry.append(child.extract())
                first_break.replace_with(entry)


def render(markdown: str, handoff: dict) -> str:
    result = subprocess.run(
        ["pandoc", "--from=gfm", "--to=html5", "--wrap=none"],
        input=markdown, capture_output=True, encoding="utf-8", check=True,
    )
    soup = BeautifulSoup(result.stdout, "html.parser")
    for tag in soup.select("script, style, nav, iframe, object, embed, link, meta, base, form"):
        tag.decompose()
    for image in soup.find_all("img"):
        image.replace_with(image.get("alt", ""))
    for tag in soup.find_all(True):
        keep = {"href"} if tag.name == "a" else {"rowspan", "colspan", "start"}
        tag.attrs = {k: v for k, v in tag.attrs.items() if k in keep}
    pattern = citation_pattern(handoff, soup)
    remove_navigation(soup)
    format_tables(soup)
    for node in soup.find_all(string=True):
        if not node.strip() or node.find_parent(["mark", "pre", "script", "style"]):
            continue
        start = 0
        for match in pattern.finditer(node):
            if match.start() > start:
                node.insert_before(node[start:match.start()])
            mark = citation_mark(soup, match.lastgroup == "identifier")
            mark.string = match.group()
            node.insert_before(mark)
            start = match.end()
        if start:
            node.replace_with(node[start:])
    format_references(soup)
    title = html.escape(soup.h1.get_text(strip=True)) if soup.h1 else "Evidence review"
    lang = "zh-CN" if re.search(r"[\u4e00-\u9fff]", markdown) else "en"
    css = STYLESHEET.read_text(encoding="utf-8")
    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{title}</title>
<style>{css}</style>
</head>
<body><main>{soup}</main></body>
</html>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="UTF-8 Markdown evidence report")
    parser.add_argument("--handoff", type=Path, help="matching citation-handoff.v1 JSON")
    parser.add_argument("--output", type=Path, help="defaults to the report's basename with .html")
    args = parser.parse_args()
    output = args.output or args.report.with_suffix(".html")
    inputs = {path.resolve() for path in (args.report, args.handoff) if path}
    if output.suffix.lower() != ".html" or output.resolve() in inputs:
        parser.error("Choose a separate .html output file.")
    handoff = json.loads(args.handoff.read_text(encoding="utf-8")) if args.handoff else {}
    try:
        page = render(args.report.read_text(encoding="utf-8"), handoff)
    except FileNotFoundError as exc:
        if exc.filename == "pandoc":
            parser.error("Install Pandoc to render HTML.")
        raise
    except subprocess.CalledProcessError as exc:
        parser.error(exc.stderr.strip())
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        staged = Path(tmp) / output.name
        staged.write_text(page, encoding="utf-8")
        staged.replace(output)
    print(f"HTML: {output}")


if __name__ == "__main__":
    main()
