"""Prepare isolated Playwright input data outside the source tree."""

from __future__ import annotations

import shutil
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

ROOT = Path("/tmp/researchinfra-playwright")
REPOSITORY = Path(__file__).resolve().parents[2]


def main() -> None:
    if ROOT.exists():
        shutil.rmtree(ROOT)
    ROOT.mkdir(mode=0o700)
    shutil.copytree(REPOSITORY / "examples" / "v1-loop", ROOT / "visual-workspace")
    write_text_pdf(ROOT / "browser-paper.pdf")
    shutil.copyfile(ROOT / "browser-paper.pdf", ROOT / "same-content-renamed.pdf")
    folder = ROOT / "folder-import"
    folder.mkdir()
    (folder / "folder-note.md").write_text(
        "# Folder selected note\n\nFolder selection is a progressive enhancement.\n",
        encoding="utf-8",
    )
    with (ROOT / "oversized.txt").open("wb") as handle:
        handle.truncate(101 * 1024 * 1024)


def write_text_pdf(path: Path) -> None:
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font)  # noqa: SLF001 - pypdf fixture construction
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
    )
    stream = DecodedStreamObject()
    stream.set_data(
        b"BT /F1 16 Tf 72 720 Td "
        b"(ResearchInfra exact browser evidence text for grounded claims.) Tj ET"
    )
    page[NameObject("/Contents")] = writer._add_object(stream)  # noqa: SLF001
    writer.add_metadata(
        {
            "/Title": "Browser Imported Paper",
            "/Author": "Ada Lovelace",
        }
    )
    with path.open("wb") as handle:
        writer.write(handle)


if __name__ == "__main__":
    main()
