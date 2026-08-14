"""Prepare isolated Playwright input data outside the source tree."""

from __future__ import annotations

import shutil
from pathlib import Path

import yaml
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

ROOT = Path("/tmp/researchinfra-playwright")
REPOSITORY = Path(__file__).resolve().parents[2]


def main() -> None:
    if ROOT.exists():
        shutil.rmtree(ROOT)
    ROOT.mkdir(mode=0o700)
    shutil.copytree(REPOSITORY / "examples" / "v1-loop", ROOT / "visual-workspace")
    add_visual_comparison_document(ROOT / "visual-workspace")
    write_text_pdf(
        ROOT / "browser-paper.pdf",
        "ResearchInfra exact browser evidence text for grounded claims.",
        "Browser Imported Paper",
    )
    write_text_pdf(
        ROOT / "comparison-paper.pdf",
        "The comparison method uses a local evidence graph and reports no benchmark result.",
        "Comparison Browser Paper",
    )
    shutil.copyfile(ROOT / "browser-paper.pdf", ROOT / "same-content-renamed.pdf")
    folder = ROOT / "folder-import"
    folder.mkdir()
    (folder / "folder-note.md").write_text(
        "# Folder selected note\n\nFolder selection is a progressive enhancement.\n",
        encoding="utf-8",
    )
    with (ROOT / "oversized.txt").open("wb") as handle:
        handle.truncate(101 * 1024 * 1024)


def write_text_pdf(path: Path, text: str, title: str) -> None:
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
    stream.set_data(f"BT /F1 16 Tf 72 720 Td ({text}) Tj ET".encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)  # noqa: SLF001
    writer.add_metadata(
        {
            "/Title": title,
            "/Author": "Ada Lovelace",
        }
    )
    with path.open("wb") as handle:
        writer.write(handle)


def add_visual_comparison_document(workspace: Path) -> None:
    source = workspace / "memory" / "documents" / "doc-demo-source"
    target = workspace / "memory" / "documents" / "doc-visual-comparison"
    shutil.copytree(source, target)
    metadata_path = target / "metadata.yaml"
    metadata = yaml.safe_load(metadata_path.read_text(encoding="utf-8"))
    comparison_text = (
        "The method uses a local evidence graph. Its limitation is a small demonstration dataset."
    )
    metadata.update(
        {
            "id": "doc-visual-comparison",
            "title": "Visual Comparison Source",
            "text_path": "memory/documents/doc-visual-comparison/text.md",
            "metadata_path": "memory/documents/doc-visual-comparison/metadata.yaml",
        }
    )
    metadata["chunks"][0].update(
        {"text": comparison_text, "start_char": 0, "end_char": len(comparison_text)}
    )
    metadata_path.write_text(yaml.safe_dump(metadata, sort_keys=False), encoding="utf-8")
    (target / "text.md").write_text(comparison_text, encoding="utf-8")


if __name__ == "__main__":
    main()
