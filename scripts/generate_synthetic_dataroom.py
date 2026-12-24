"""Generate a 4-file synthetic data room ('Project Meridian') for local demos and tests.

Contains 100% synthetic data with planted cross-document discrepancies so
dataroom-redflags produces real verified red flags and citations.
"""

from __future__ import annotations

from pathlib import Path
import openpyxl
from docx import Document as DocxDocument


def _write_minimal_pdf(path: Path, pages: list[str]) -> None:
    """Write a clean, valid text PDF without external PDF-writer dependencies."""
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    # 1: Catalog, 2: Pages, 3: Font
    add_obj(b"<< /Type /Catalog /Pages 2 0 R >>")
    add_obj(b"")  # placeholder for /Pages
    add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids: list[int] = []
    for text in pages:
        lines = text.splitlines()
        stream_lines = ["BT", "/F1 11 Tf", "50 750 Td", "15 TL"]
        for line in lines:
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream_lines.append(f"({escaped}) Tj T*")
        stream_lines.append("ET")
        stream_bytes = "\n".join(stream_lines).encode("latin-1", errors="replace")
        content_id = add_obj(
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream"
        )
        page_id = add_obj(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(obj)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    path.write_bytes(bytes(out))


def generate_meridian(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. CIM PDF (claims higher FY25 revenue and EBITDA than audited financials)
    _write_minimal_pdf(
        out_dir / "01_CIM_Project_Meridian.pdf",
        [
            "CONFIDENTIAL INFORMATION MEMORANDUM - PROJECT MERIDIAN (SYNTHETIC)\n"
            "Meridian Precision Components Pvt. Ltd.\n"
            "FY25 Revenue: Rs. 142.0 Cr (24% YoY growth).\n"
            "FY25 Adjusted EBITDA: Rs. 28.4 Cr (20.0% margin).\n"
            "Top customer Helios Mobility accounts for 31% of revenue under a 5-year MSA.\n"
            "Zero material pending litigation or tax disputes as of March 31, 2025.",
            "Section 4 - Facilities & Related Parties\n"
            "The Pune manufacturing plant is leased on an arm's-length basis from Meridian Infra LLP.\n"
            "Management confirms all GST and income tax filings are current with no outstanding notices.",
        ],
    )

    # 2. Audited Financials PDF (lower revenue, related-party disclosure, tax dispute)
    _write_minimal_pdf(
        out_dir / "02_Audited_Financials_FY25.pdf",
        [
            "INDEPENDENT AUDITOR'S REPORT & FINANCIAL STATEMENTS - FY25 (SYNTHETIC)\n"
            "Meridian Precision Components Pvt. Ltd.\n"
            "Revenue from Operations (FY25): Rs. 126.5 Cr (vs Rs. 114.2 Cr in FY24).\n"
            "EBITDA (FY25): Rs. 19.8 Cr (15.7% margin).\n"
            "Note 18 - Related Party Transactions: Annual lease rent of Rs. 4.8 Cr paid to Meridian Infra LLP, "
            "an entity 80% owned by the Managing Director's family (42% above independent market valuation).",
            "Note 22 - Contingent Liabilities:\n"
            "GST demand notice of Rs. 6.4 Cr received in January 2025 regarding input tax credit mismatches for FY22-FY23.\n"
            "Company has filed an appeal; no provision has been recognized in the financial statements.",
        ],
    )

    # 3. Customer MSA DOCX (change-of-control termination clause + concentration)
    doc = DocxDocument()
    doc.add_heading("MASTER SUPPLY AGREEMENT - HELIOS MOBILITY (SYNTHETIC)", level=1)
    doc.add_paragraph(
        "This Master Supply Agreement is entered into between Helios Mobility Ltd. and Meridian Precision Components Pvt. Ltd."
    )
    doc.add_paragraph(
        "Section 11.4 Change of Control: Helios Mobility may terminate this Agreement immediately upon written notice "
        "without penalty if more than 25% of Meridian's voting equity is transferred to a new investor without prior written consent."
    )
    doc.add_paragraph(
        "Schedule B: FY25 purchase volume represented 44% of Supplier's total billed revenue (Rs. 55.7 Cr)."
    )
    doc.save(out_dir / "03_Top_Customer_MSA_Helios.docx")

    # 4. Financial Model XLSX (revenue tie-out mismatch + working capital aging)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "P&L Summary"
    ws.append(["Metric (Rs. Cr)", "FY23", "FY24", "FY25"])
    ws.append(["Revenue", 98.4, 114.2, 126.5])
    ws.append(["EBITDA", 16.1, 18.5, 19.8])
    ws.append(["Receivables > 180 days", 2.1, 3.4, 11.9])
    wb.save(out_dir / "04_Financial_Model_FY23_FY25.xlsx")

    # 5. Board Minutes TXT
    (out_dir / "05_Board_Minutes_Q4_FY25.txt").write_text(
        "MINUTES OF THE BOARD OF DIRECTORS - MERIDIAN PRECISION COMPONENTS (SYNTHETIC)\n"
        "Date: March 18, 2025\n"
        "Item 3: CFO noted that Rs. 11.9 Cr of receivables aged over 180 days relate to two distressed Tier-2 distributors.\n"
        "Item 4: Board approved renewing the Meridian Infra LLP lease for 7 years with an 8% annual escalation clause.\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    generate_meridian(Path(__file__).resolve().parent.parent / "examples" / "synthetic-dataroom")
    print("Generated examples/synthetic-dataroom")
