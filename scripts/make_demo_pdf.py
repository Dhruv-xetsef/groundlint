"""Write the two-page PDF used by ``groundlint demo`` (no PDF library needed).

Run from the repository root:  python scripts/make_demo_pdf.py
"""

from __future__ import annotations

import textwrap
from pathlib import Path

TARGET = Path("src/groundlint/demo/sources/northwind-annual-report.pdf")

# Each page is a list of (is_heading, text). Northwind Robotics is fictional.
PAGES = [
    [
        (True, "Northwind Robotics: Annual Report, Fiscal 2025"),
        (True, "Financial highlights"),
        (
            False,
            "Northwind Robotics reported revenue of $48.2 million in fiscal 2025, up 31 percent "
            "from the prior year. The company ended the year with 310 full-time employees. "
            "Gross margin improved to 54 percent, driven by lower component costs. Research and "
            "development spending rose to $9.7 million.",
        ),
    ],
    [
        (True, "Letter from the Chief Executive"),
        (
            False,
            'Chief Executive Maya Chen wrote: "We do not plan to raise prices for existing '
            'customers in 2026." Demand for warehouse automation remained strong.',
        ),
        (True, "Products"),
        (
            False,
            "Northwind's newest picking system, the Nimbus 3, shipped to 112 customer sites "
            "during the year. The Nimbus control software is written in Python.",
        ),
    ],
]


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _content(blocks: list[tuple[bool, str]]) -> bytes:
    commands = []
    y = 760
    for heading, text in blocks:
        font, size, leading, width = ("F2", 13, 20, 70) if heading else ("F1", 11, 16, 84)
        for line in textwrap.wrap(text, width):
            commands.append(f"BT /{font} {size} Tf 60 {y} Td ({_escape(line)}) Tj ET")
            y -= leading
        y -= 10
    return "\n".join(commands).encode("latin-1")


def build(document: list[list[tuple[bool, str]]] = PAGES) -> bytes:
    """A PDF with one page per entry of ``document`` (also used by the tests)."""
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog = add(b"")  # filled in once the page tree exists
    tree = add(b"")
    regular = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    bold = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
    pages = []
    for blocks in document:
        stream = _content(blocks)
        content = add(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
        pages.append(
            add(
                b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
                b"/Resources << /Font << /F1 %d 0 R /F2 %d 0 R >> >> >>"
                % (tree, content, regular, bold)
            )
        )
    kids = b" ".join(b"%d 0 R" % page for page in pages)
    objects[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % tree
    objects[tree - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(pages))

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\n" % (len(objects) + 1, catalog)
    out += b"startxref\n%d\n%%%%EOF\n" % xref
    return bytes(out)


if __name__ == "__main__":
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_bytes(build())
    print(f"wrote {TARGET}")
