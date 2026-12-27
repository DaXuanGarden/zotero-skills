"""Regression checks for the optional, read-only browser export."""
import importlib.util
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


@unittest.skipUnless(shutil.which("pandoc") and importlib.util.find_spec("bs4"),
                     "HTML export needs Pandoc and beautifulsoup4")
class ReaderTests(unittest.TestCase):
    def page(self, source, handoff=None):
        from bs4 import BeautifulSoup
        from render_evidence_html import render

        doc = BeautifulSoup(render(source, handoff or {}), "html.parser")
        self.assertFalse(doc.select("a, [href], script, [onclick], nav, mark mark, mark:not(.citation)"))
        return doc

    def test_citations_without_navigation(self):
        doc = self.page("""# Review

[Methods](#methods) · [Discussion](#discussion)

### Methods

<a id="check-01"></a>

Meta-analysis by Doe et al. ([2022](#r001), 4,012 participants) ([Smith et al., 2021](#r002)).

### Discussion

Text (Bergström et al., 2023) and (New Study Group, 2020). OR 1.07 (95% CI 1.02–1.14).
""", {"placements": [{"copy_ready_citation": "(New Study Group, 2020)"}]})
        self.assertEqual(len(doc.find_all("p")), 2)
        self.assertNotIn("check-01", doc.main.get_text())
        self.assertEqual([m.get_text() for m in doc.select("mark")], [
            "Doe et al.", "2022", "(Smith et al., 2021)",
            "(Bergström et al., 2023)", "(New Study Group, 2020)",
        ])
        self.assertIn("Doe et al. (2022, 4,012 participants)", doc.p.get_text())

    def test_bibliography_and_table(self):
        doc = self.page("""| 作者年份 | 检索词 | 记录 | PMID | DOI |
| --- | --- | --- | --- | --- |
| (2022) | Doe 2022 | [R001](#r001) | [12345678](https://pubmed.ncbi.nlm.nih.gov/12345678/) | 10.1000/example |

### R001

**Doe et al., 2022** Example.<br>
PMID 12345678 · DOI [10.1000/example](https://doi.org/10.1000/example)
""")
        self.assertEqual(len(doc.select("td mark")), 5)
        self.assertEqual(len(doc.select("td mark.identifier")), 3)
        self.assertEqual(len(doc.select("article.reference mark")), 4)
        self.assertIn("Doe et al., 2022", doc.select_one(".entry mark").get_text())


if __name__ == "__main__":
    unittest.main()
