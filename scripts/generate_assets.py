"""Generate crisp README visuals (assets/demo.gif, assets/approval-card.png) and Teams manifest icons."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
MANIFEST = ROOT / "teams-manifest"


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def _mono(size: int) -> ImageFont.ImageFont:
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    ):
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def _draw_header(draw: ImageDraw.ImageDraw, width: int) -> None:
    # Microsoft Teams-inspired dark purple/slate top bar
    draw.rectangle([0, 0, width, 54], fill=(43, 45, 92))
    draw.text((22, 16), "Microsoft Teams  |  #deal-room-meridian  --  Deal Diligence Agent", fill=(255, 255, 255), font=_font(17, bold=True))
    draw.rounded_rectangle([width - 210, 13, width - 18, 41], radius=6, fill=(26, 127, 90))
    draw.text((width - 196, 19), "private-llm-gateway", fill=(255, 255, 255), font=_font(13, bold=True))


def _draw_user_msg(draw: ImageDraw.ImageDraw, y: int, text: str) -> int:
    draw.rounded_rectangle([320, y, 892, y + 48], radius=10, fill=(232, 235, 250), outline=(185, 192, 232))
    draw.text((336, y + 7), "Aarav Mehta (VP, Deal Team)  04:05", fill=(74, 82, 135), font=_font(12, bold=True))
    draw.text((336, y + 25), text, fill=(25, 28, 45), font=_mono(13))
    return y + 60


def _draw_card(draw: ImageDraw.ImageDraw, x: int, y: int, w: int, h: int, accent: tuple[int, int, int], title: str, lines: list[tuple[str, tuple[int, int, int], bool]], buttons: list[tuple[str, tuple[int, int, int], tuple[int, int, int]]] | None = None) -> int:
    draw.rounded_rectangle([x, y, x + w, y + h], radius=10, fill=(255, 255, 255), outline=(210, 215, 226), width=2)
    draw.rounded_rectangle([x, y, x + 6, y + h], radius=3, fill=accent)
    draw.text((x + 20, y + 12), "Deal Diligence Agent  [BOT]", fill=(100, 108, 125), font=_font(11, bold=True))
    draw.text((x + 20, y + 30), title, fill=accent, font=_font(16, bold=True))
    cy = y + 56
    for text, color, is_mono in lines:
        f = _mono(12) if is_mono else _font(13)
        draw.text((x + 20, cy), text, fill=color, font=f)
        cy += 20
    if buttons:
        bx = x + 20
        by = y + h - 44
        for label, bg, fg in buttons:
            bw = max(116, len(label) * 9 + 28)
            draw.rounded_rectangle([bx, by, bx + bw, by + 30], radius=6, fill=bg, outline=(190, 196, 210))
            draw.text((bx + 14, by + 7), label, fill=fg, font=_font(13, bold=True))
            bx += bw + 12
    return y + h + 14


def build_approval_card_png() -> None:
    w, h = 920, 520
    img = Image.new("RGB", (w, h), (244, 246, 250))
    draw = ImageDraw.Draw(img)
    _draw_header(draw, w)
    _draw_card(
        draw,
        28,
        74,
        w - 56,
        420,
        (180, 62, 42),
        "Approval Required: Project Meridian (Rev 1)",
        [
            ("Approval ID: apr-8f3aed2619  |  Gateway ID: plg-apr-42  |  Docs: 5  |  Dropped Hallucinations: 0", (70, 78, 95), True),
            ("Recipient: Investment Committee <ic-review@synthetic-fund.example>", (45, 52, 68), False),
            ("Subject: [IC Diligence Draft] Project Meridian: 3 Verified Red Flags", (45, 52, 68), False),
            ("------------------------------------------------------------------------------------------", (200, 206, 218), True),
            ("VERIFIED RED FLAGS (Citation-Checked by dataroom-redflags):", (28, 34, 48), False),
            ("  [HIGH] Change-of-control termination in top customer MSA -- 03_Top_Customer_MSA_Helios.docx", (155, 34, 34), False),
            ("  [HIGH] Cross-document mismatch: FY25 Revenue (Rs. 142.0 Cr CIM vs Rs. 126.5 Cr Audited)", (155, 34, 34), False),
            ("  [HIGH] Cross-document mismatch: FY25 EBITDA (Rs. 28.4 Cr CIM vs Rs. 19.8 Cr Audited)", (155, 34, 34), False),
            ("------------------------------------------------------------------------------------------", (200, 206, 218), True),
            ("DRAFT OUTBOUND IC EMAIL (Held at human approval gate):", (28, 34, 48), False),
            ("  Team, completed diligence scan of Project Meridian (5 files, 3 verified flags, 0 dropped).", (55, 62, 78), True),
            ("  Next step: Request seller reconciliation on FY25 revenue/EBITDA and Helios consent terms.", (55, 62, 78), True),
            ("Reviewer note: [ Verified citations; cleared for IC distribution.                       ]", (90, 98, 115), True),
        ],
        buttons=[
            ("Approve & Send", (26, 127, 90), (255, 255, 255)),
            ("Edit Draft", (236, 240, 246), (30, 36, 52)),
            ("Reject", (196, 48, 48), (255, 255, 255)),
        ],
    )
    ASSETS.mkdir(parents=True, exist_ok=True)
    img.save(ASSETS / "approval-card.png")


def build_demo_gif() -> None:
    w, h = 920, 560
    frames: list[Image.Image] = []
    durations: list[int] = []

    def new_frame() -> tuple[Image.Image, ImageDraw.ImageDraw]:
        im = Image.new("RGB", (w, h), (244, 246, 250))
        d = ImageDraw.Draw(im)
        _draw_header(d, w)
        return im, d

    # Frame 1: User command + Instant Ack (<100ms)
    im, d = new_frame()
    y = _draw_user_msg(d, 72, "/diligence Project Meridian examples/synthetic-dataroom")
    _draw_card(
        d,
        28,
        y,
        740,
        152,
        (43, 86, 160),
        "Diligence job queued: Project Meridian  (Instant Ack <100ms)",
        [
            ("Running dataroom-redflags in the background. Progress posts proactively.", (60, 68, 84), False),
            ("Job ID: job-83358cd5  |  Data Room: examples/synthetic-dataroom", (45, 52, 68), True),
            ("Gate: Human approval required before any outbound send", (26, 127, 90), False),
        ],
    )
    frames.append(im)
    durations.append(1700)

    # Frame 2: Proactive Progress 55%
    im, d = new_frame()
    y = _draw_user_msg(d, 72, "/diligence Project Meridian examples/synthetic-dataroom")
    y = _draw_card(
        d,
        28,
        y,
        740,
        118,
        (43, 86, 160),
        "Diligence job queued: Project Meridian",
        [
            ("Job ID: job-83358cd5  |  Status: Running in background worker", (60, 68, 84), True),
        ],
    )
    _draw_card(
        d,
        28,
        y,
        740,
        186,
        (140, 88, 20),
        "Running diligence: Project Meridian  [Proactive Update]",
        [
            ("[######----] 55%  |  Stage: Running dataroom-redflags", (140, 88, 20), True),
            ("Executing cross-document tie-outs, open-model extraction & citation checks.", (60, 68, 84), False),
            ("  [x] Validated 5 synthetic data-room files (PDF, DOCX, XLSX, TXT)", (35, 115, 75), False),
            ("  [ ] Verifying verbatim quotes & drafting IC cover email...", (90, 98, 115), False),
        ],
    )
    frames.append(im)
    durations.append(1800)

    # Frame 3: Approval Adaptive Card
    im, d = new_frame()
    _draw_card(
        d,
        28,
        72,
        w - 56,
        460,
        (180, 62, 42),
        "Approval Required: Project Meridian (Rev 1)",
        [
            ("Approval ID: apr-8f3aed2619  |  Gateway: plg-apr-42  |  Docs: 5  |  Flags: 3", (70, 78, 95), True),
            ("Recipient: Investment Committee <ic-review@synthetic-fund.example>", (45, 52, 68), False),
            ("VERIFIED RED FLAGS (Citation-Checked):", (28, 34, 48), False),
            ("  [HIGH] Change-of-control termination in Helios MSA -- 03_Top_Customer_MSA_Helios.docx", (155, 34, 34), False),
            ("  [HIGH] FY25 Revenue mismatch: Rs. 142.0 Cr (CIM) vs Rs. 126.5 Cr (Audited)", (155, 34, 34), False),
            ("  [HIGH] FY25 EBITDA mismatch: Rs. 28.4 Cr (CIM) vs Rs. 19.8 Cr (Audited)", (155, 34, 34), False),
            ("DRAFT OUTBOUND IC EMAIL (Held Until Approved):", (28, 34, 48), False),
            ("  Team, completed scan of Project Meridian (5 files, 3 verified flags, 0 dropped).", (55, 62, 78), True),
            ("  Next step: Request seller reconciliation & Helios written consent before IC.", (55, 62, 78), True),
            ("Clicking: [Approve & Send]  -->  syncs with private-llm-gateway /v1/approvals", (26, 127, 90), True),
        ],
        buttons=[
            ("Approve & Send", (26, 127, 90), (255, 255, 255)),
            ("Edit Draft", (236, 240, 246), (30, 36, 52)),
            ("Reject", (196, 48, 48), (255, 255, 255)),
        ],
    )
    frames.append(im)
    durations.append(2800)

    # Frame 4: Decision Receipt + Audit Trail
    im, d = new_frame()
    _draw_card(
        d,
        28,
        72,
        w - 56,
        360,
        (26, 127, 90),
        "Approved & Dispatched: Project Meridian",
        [
            ("Approval ID: apr-8f3aed2619  |  Status: DISPATCHED  |  Revision: 2", (26, 127, 90), True),
            ("Decided By: Aarav Mehta (aad-analyst-01)", (45, 52, 68), False),
            ("Note: Verified citations; cleared for IC distribution.", (45, 52, 68), False),
            ("Outbox Receipt: outbox/apr-8f3aed2619_rev2.json", (45, 52, 68), True),
            ("------------------------------------------------------------------------------------------", (200, 206, 218), True),
            ("IMMUTABLE AUDIT TRAIL (SQLite + private-llm-gateway):", (28, 34, 48), False),
            ("  04:05:01Z  CREATED     (rev 1)  Draft created; held at approval gate", (60, 68, 84), True),
            ("  04:05:14Z  EDITED      (rev 2)  Added partner concentration note", (60, 68, 84), True),
            ("  04:05:22Z  APPROVED    (rev 2)  Approved via Teams Adaptive Card + PLG /approve", (26, 127, 90), True),
            ("  04:05:22Z  DISPATCHED  (rev 2)  Written once to outbox (double-send blocked)", (26, 127, 90), True),
        ],
    )
    frames.append(im)
    durations.append(2600)

    ASSETS.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        ASSETS / "demo.gif",
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )


def build_manifest_icons() -> None:
    MANIFEST.mkdir(parents=True, exist_ok=True)
    # 192x192 color icon
    color = Image.new("RGBA", (192, 192), (27, 75, 114, 255))
    cd = ImageDraw.Draw(color)
    cd.rounded_rectangle([28, 28, 164, 164], radius=24, outline=(255, 255, 255, 255), width=8)
    cd.text((54, 62), "DA", fill=(255, 255, 255, 255), font=_font(58, bold=True))
    color.save(MANIFEST / "color.png")

    # 32x32 outline icon (transparent bg, white glyph)
    outline = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    od = ImageDraw.Draw(outline)
    od.rounded_rectangle([3, 3, 28, 28], radius=5, outline=(255, 255, 255, 255), width=2)
    od.text((7, 8), "D", fill=(255, 255, 255, 255), font=_font(14, bold=True))
    outline.save(MANIFEST / "outline.png")


if __name__ == "__main__":
    build_approval_card_png()
    build_demo_gif()
    build_manifest_icons()
    print("Generated assets/approval-card.png, assets/demo.gif, and teams-manifest icons")
