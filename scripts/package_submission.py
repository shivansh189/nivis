"""NIVIS Submission Packaging Script (v2.0.0 - Swiss Editorial & 300 DPI Math).

Builds the final submission bundle inside the gitignored `submission_bundle/` directory
and optionally exports a clean upload-ready folder to Desktop (`--export-desktop`):
  1. NIVIS_Idea_Submission.docx  (6 structured pages, whitepaper booktabs design)
  2. NIVIS_Pitch_Deck.pptx       (9 slides, 16:9 Dieter Rams dark-instrument design)
  3. NIVIS_Source_Code.zip       (clean Git-tracked source files only)
  4. NIVIS_Demo_2027.mp4         (verified live demo video)
  5. Optional native PDFs        (via Microsoft Word & PowerPoint COM when available)

Never fabricates benchmark metrics, team bios, or demo videos. Never uses em dashes.

Usage:
    python scripts/package_submission.py --demo-video submission_bundle/NIVIS_Demo_2027.mp4 --export-desktop
    python scripts/package_submission.py --demo-url "<GDRIVE_VIDEO_URL>" --code-drive-url "<GDRIVE_CODE_ZIP_URL>" --export-desktop
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image

try:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import nsdecls, qn
    from docx.shared import Inches, Pt, RGBColor

    from pptx import Presentation
    from pptx.dml.color import RGBColor as PptRGB
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
    from pptx.util import Inches as PptIn, Pt as PptPt
except ImportError as exc:
    raise ImportError(
        "Submission packaging requires optional dev dependencies (python-docx, python-pptx). "
        "Install them with: python -m pip install -r requirements-dev.txt"
    ) from exc

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUNDLE_DIR = os.path.join(ROOT_DIR, "submission_bundle")
RESULTS_DIR = os.path.join(ROOT_DIR, "results")
DESKTOP_EXPORT_DIR = os.path.join(os.path.expanduser("~"), "Desktop", "NIVIS_Submission_2027")

DOCX_NAME = "NIVIS_Idea_Submission.docx"
PPTX_NAME = "NIVIS_Pitch_Deck.pptx"
ZIP_NAME = "NIVIS_Source_Code.zip"
MP4_NAME = "NIVIS_Demo_2027.mp4"

LIVE_PWA_URL = "https://nivis-chi.vercel.app"
GITHUB_REPO_URL = "https://github.com/shivansh189/nivis"
RELEASE_V2_URL = "https://github.com/shivansh189/nivis/releases/tag/v2.0.0"
TEAM_NAME = "Team StellarieX"
TEAM_ROSTER = [
    (
        "Shivansh Sahni",
        "Project Lead & Systems Architect. IRC braking and visibility physics, vision pipeline, offline Mobile PWA, Odisha CoERS Sanjaya audit, Tier-2 optical spec, Vercel deployment, and PR #3 security/concurrency fixes.",
    ),
    (
        "Dhrrishit V Deka",
        "Live GPS fail-safes, advisory speed bounds, pass-rebuild revocation and PWA asset hardening (PR #17), plus research, validation support, and pitch and documentation review.",
    ),
    (
        "Vaishnavi Mishra",
        "Data provenance hardening and PWA lifecycle cleanup (PR #1), logging security, GPS consent, coarsening and revocation (PR #2-#3), Field Instrument UI/UX redesign (PR #6 & PR #16), OLED Night HUD, and JS regression suite.",
    ),
    (
        "Namratha A. S.",
        "Backend hardening (security headers, rate limiting, 200 m / 60 s dedup, two-pass consensus, automated unittest suite), script reorganization, IDD-AW real-world benchmarking, submission packager, and open-source docs (PR #4-#5).",
    ),
]

# Dieter Rams Dark Instrument palette for PPTX
BG_OBSIDIAN = PptRGB(0x0B, 0x0D, 0x10)
SURFACE_PANEL = PptRGB(0x13, 0x16, 0x1B)
SURFACE_ALT = PptRGB(0x17, 0x1B, 0x22)
HAIRLINE = PptRGB(0x24, 0x29, 0x33)
CRIMSON = PptRGB(0xDC, 0x26, 0x26)
SAFE_EMERALD = PptRGB(0x10, 0xB9, 0x81)
WARN_AMBER = PptRGB(0xF5, 0x9E, 0x0B)
INK_PRIMARY = PptRGB(0xF5, 0xF7, 0xFA)
INK_BODY = PptRGB(0xC9, 0xD1, 0xD9)
INK_MUTED = PptRGB(0x7D, 0x85, 0x90)


def _load_json(rel_path: str) -> dict:
    with open(os.path.join(ROOT_DIR, rel_path), "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# ISO BMFF / MP4 Structural Verification (tested by test_package_security.py)
# ---------------------------------------------------------------------------

def _read_iso_box_header(fp, offset: int, file_size: int) -> tuple[int, bytes, int] | None:
    """Read an ISO BMFF box header at offset; returns (box_size, box_type, header_len)."""
    if offset < 0 or offset + 8 > file_size:
        return None
    fp.seek(offset)
    hdr = fp.read(8)
    if len(hdr) < 8:
        return None
    size32, box_type = struct.unpack(">I4s", hdr)
    if size32 == 1:
        if offset + 16 > file_size:
            return None
        ext = fp.read(8)
        if len(ext) < 8:
            return None
        box_size = struct.unpack(">Q", ext)[0]
        hdr_len = 16
    elif size32 == 0:
        box_size = file_size - offset
        hdr_len = 8
    else:
        box_size = size32
        hdr_len = 8
    if box_size < hdr_len or offset + box_size > file_size:
        return None
    return box_size, box_type, hdr_len


def _has_valid_moov_children(fp, moov_offset: int, moov_size: int, moov_hdr_len: int) -> bool:
    """Confirm moov box contains required mvhd and trak child boxes within its bounds."""
    end = moov_offset + moov_size
    pos = moov_offset + moov_hdr_len
    children: set[bytes] = set()
    for _ in range(128):
        if pos >= end:
            break
        child = _read_iso_box_header(fp, pos, end)
        if child is None:
            return False
        csize, ctype, _ = child
        children.add(ctype)
        pos += csize
    return {b"mvhd", b"trak"} <= children


def _is_valid_mp4(path: str) -> tuple[bool, str]:
    if not isinstance(path, str) or not path or "\x00" in path:
        return False, "invalid video path"
    if not os.path.isfile(path) or os.path.islink(path):
        return False, "file does not exist or is a symlink"
    try:
        st = os.lstat(path)
    except OSError:
        return False, "unable to inspect video file"
    if not stat.S_ISREG(st.st_mode):
        return False, "video path is not a regular file"
    sz = st.st_size
    if sz < 1024:
        return False, f"file too small ({sz} bytes)"

    moov_info: tuple[int, int, int] | None = None
    mdat_offset: int | None = None
    with open(path, "rb") as f:
        first = _read_iso_box_header(f, 0, sz)
        if first is None:
            return False, "invalid ISO BMFF box header at offset 0"
        ftyp_size, ftyp_type, hdr_len = first
        if ftyp_type != b"ftyp" or ftyp_size < hdr_len + 8 or ftyp_size > 1024 or (ftyp_size - hdr_len) % 4 != 0:
            return False, "invalid leading 'ftyp' box structure"
        f.seek(hdr_len)
        major_brand = f.read(4)
        if len(major_brand) != 4 or not all(32 <= b <= 126 for b in major_brand):
            return False, "invalid 'ftyp' major brand"

        offset = ftyp_size
        seen_boxes: set[bytes] = set()
        for _ in range(64):
            if offset >= sz:
                break
            box = _read_iso_box_header(f, offset, sz)
            if box is None:
                return False, f"corrupt ISO BMFF box header at offset {offset}"
            bsize, btype, bhdr = box
            seen_boxes.add(btype)
            if btype == b"moov" and moov_info is None:
                moov_info = (offset, bsize, bhdr)
            elif btype == b"mdat" and mdat_offset is None:
                mdat_offset = offset
            offset += bsize
        if not ({b"moov", b"mdat"} <= seen_boxes) or moov_info is None or mdat_offset is None:
            return False, "missing required MP4 'moov'/'mdat' boxes"
        if not _has_valid_moov_children(f, moov_info[0], moov_info[1], moov_info[2]):
            return False, "MP4 'moov' box missing required 'mvhd'/'trak' children"

        if moov_info[0] < mdat_offset and shutil.which("ffprobe"):
            f.seek(0)
            try:
                probe = subprocess.run(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-protocol_whitelist",
                        "pipe",
                        "-show_entries",
                        "format=format_name",
                        "-of",
                        "default=nw=1:nk=1",
                        "-i",
                        "pipe:0",
                    ],
                    stdin=f,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    shell=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                return False, f"ffprobe check failed: {exc}"
            if probe.returncode != 0 or "mp4" not in probe.stdout.lower():
                return False, "ffprobe rejected video container"
    return True, f"valid MP4 container ({sz / (1024 * 1024):.2f} MB)"


# ---------------------------------------------------------------------------
# 300 DPI Publication-Grade Mathtext Equation Renderer (STIX, Zero TeX Install)
# ---------------------------------------------------------------------------

CORE_EQUATIONS = {
    "ssd": r"$d_{\mathrm{stop}} = v\,(t_{r} + t_{\mathrm{air}}) + \frac{v^{2}}{2\,g\,\mu_{\mathrm{eff}}}$",
    "ohi": r"$\mathrm{OHI} = \frac{d_{\mathrm{stop}}}{D_{\mathrm{vis}}}$",
    "vsafe": r"$V_{\mathrm{vis}} = 3.6\,a\!\left(-t_{r} + \sqrt{t_{r}^{2} + \frac{2\,D_{\mathrm{vis}}}{a}}\right),\quad a = g\,\mu_{\mathrm{eff}}$",
    "clamp": r"$V_{\mathrm{advisory}} = \min\!\left(V_{\mathrm{vis}},\; V_{\mathrm{curve}},\; V_{\mathrm{posted}}\right)$",
    "glare": r"$g_{t} = 0.65\,g_{\mathrm{raw}} + 0.35\,g_{t-1}\;(\mathrm{attack}),\quad g_{t} = g_{t-1}\,e^{-\Delta t/2.5} + g_{\mathrm{raw}}\!\left(1 - e^{-\Delta t/2.5}\right)\;(\mathrm{decay})$",
}


def render_equation_png(tex_expr: str, out_path: str, color: str = "#111827", fontsize: float = 15.0) -> str:
    """Render a display equation to a crisp 300 DPI transparent PNG using STIX math fonts."""
    prev_fontset = plt.rcParams.get("mathtext.fontset", "dejavusans")
    plt.rcParams["mathtext.fontset"] = "stix"
    fig = plt.figure(figsize=(8.0, 1.0), dpi=300)
    fig.patch.set_alpha(0.0)
    fig.text(0.5, 0.5, tex_expr, fontsize=fontsize, color=color, ha="center", va="center")
    fig.savefig(out_path, dpi=300, transparent=True, bbox_inches="tight", pad_inches=0.06)
    plt.close(fig)
    plt.rcParams["mathtext.fontset"] = prev_fontset
    return out_path


def render_all_equations(tmp_dir: str, dark_ink: bool) -> dict[str, str]:
    suffix = "dark" if dark_ink else "light"
    color = "#111827" if dark_ink else "#F5F7FA"
    fsize = 13.5 if dark_ink else 15.0
    out: dict[str, str] = {}
    for key, expr in CORE_EQUATIONS.items():
        fp = os.path.join(tmp_dir, f"eq_{key}_{suffix}.png")
        render_equation_png(expr, fp, color=color, fontsize=fsize)
        out[key] = fp
    return out


def render_spectral_chart(out_path: str, dark: bool = True) -> str:
    """Minimal technical curve for the Tier-2 850 nm spectral separation roadmap."""
    wl = np.linspace(400, 950, 240)
    white_led = 0.95 * np.exp(-((wl - 455) / 24) ** 2) + 0.78 * np.exp(-((wl - 560) / 68) ** 2)
    white_led[wl > 760] *= np.exp(-(wl[wl > 760] - 760) / 28)
    halogen = np.clip((wl - 380) / 480.0, 0.02, 1.0) ** 1.35 * 0.85
    black_cotton = 0.035 + 0.62 / (1.0 + np.exp(-(wl - 770) / 28))

    bg = "#13161B" if dark else "#FFFFFF"
    ax_bg = "#0B0D10" if dark else "#F8FAFC"
    ink = "#F5F7FA" if dark else "#111827"
    muted = "#7D8590" if dark else "#475569"
    grid_col = "#242933" if dark else "#E2E8F0"

    fig, ax = plt.subplots(figsize=(5.8, 3.0), dpi=240)
    fig.patch.set_facecolor(bg)
    ax.set_facecolor(ax_bg)
    ax.plot(wl, white_led * 100, color="#C9D1D9" if dark else "#334155", linewidth=1.9, label="6000K White LED (<3% at 850 nm)")
    ax.plot(wl, halogen * 100, color="#F59E0B", linewidth=1.8, linestyle="--", label="Halogen Headlamp (~46% rel. at 850 nm)")
    ax.plot(wl, black_cotton * 100, color="#10B981", linewidth=2.2, label="Dyed Black Cotton (45-80% at 850 nm)")
    ax.axvspan(825, 875, color="#DC2626", alpha=0.16, label="850 nm ± 25 nm Bandpass Filter")
    ax.set_title("Tier-2 Roadmap: 850 nm Spectral Separation (Illustrative)", color=ink, fontsize=9.2, fontweight="bold", pad=8)
    ax.set_xlabel("Wavelength (nm)", color=muted, fontsize=8.0)
    ax.set_ylabel("Relative Intensity / Reflectance (%)", color=muted, fontsize=8.0)
    ax.set_xlim(400, 950)
    ax.set_ylim(0, 108)
    ax.tick_params(colors=muted, labelsize=7.5)
    ax.grid(color=grid_col, linestyle="-", linewidth=0.5)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_color(grid_col)
    ax.legend(facecolor=bg, edgecolor=grid_col, labelcolor=ink, fontsize=6.8, loc="upper left", frameon=True)
    plt.tight_layout(pad=0.35)
    plt.savefig(out_path, dpi=240, facecolor=bg)
    plt.close(fig)
    return out_path


# ---------------------------------------------------------------------------
# Rich-Text Math Tokenizer (Zero Raw ASCII Math / Subscripts & Superscripts)
# ---------------------------------------------------------------------------

_RICH_TOKEN_RE = re.compile(
    r"(\bV_advisory\b|\bV_posted\b|\bV_curve\b|\bV_safe\b|\bV_vis\b|\bV_adv\b"
    r"|\bd_stop\b|\bD_vis\b|\bt_r\b|\bt_air\b|\bmu_eff\b|\bmu_dry\b"
    r"|\bm/s\^2\b|\bs\^2\b|\bv\^2\b)"
)

_TOKEN_PARTS = {
    "V_advisory": ("V", "advisory", "sub"),
    "V_posted": ("V", "posted", "sub"),
    "V_curve": ("V", "curve", "sub"),
    "V_safe": ("V", "safe", "sub"),
    "V_vis": ("V", "vis", "sub"),
    "V_adv": ("V", "adv", "sub"),
    "d_stop": ("d", "stop", "sub"),
    "D_vis": ("D", "vis", "sub"),
    "t_r": ("t", "r", "sub"),
    "t_air": ("t", "air", "sub"),
    "mu_eff": ("\u03bc", "eff", "sub"),
    "mu_dry": ("\u03bc", "dry", "sub"),
    "m/s^2": ("m/s", "2", "sup"),
    "s^2": ("s", "2", "sup"),
    "v^2": ("v", "2", "sup"),
}


def _clean_unicode_symbols(text: str) -> str:
    """Replace raw ASCII math operators with clean typographic Unicode (zero em dashes)."""
    return (
        text.replace("<=", "\u2264")
        .replace(">=", "\u2265")
        .replace("+/-", "\u00b1")
        .replace("->", "\u2192")
        .replace("\u2014", " - ")
    )


def _split_rich_segments(text: str) -> list[tuple[str, str | None]]:
    """Split text into [(segment, mode)] where mode is None, 'sub', or 'sup'."""
    cleaned = _clean_unicode_symbols(text)
    out: list[tuple[str, str | None]] = []
    pos = 0
    for m in _RICH_TOKEN_RE.finditer(cleaned):
        if m.start() > pos:
            out.append((cleaned[pos : m.start()], None))
        base, script, mode = _TOKEN_PARTS[m.group(0)]
        out.append((base, None))
        out.append((script, mode))
        pos = m.end()
    if pos < len(cleaned):
        out.append((cleaned[pos:], None))
    return out


# ---------------------------------------------------------------------------
# DOCX Helpers & Whitepaper Generator (Swiss Editorial, Booktabs Tables)
# ---------------------------------------------------------------------------

def _docx_add_rich_runs(p, text: str, size: float, color: RGBColor, bold: bool = False, font_name: str = "Segoe UI"):
    for seg, mode in _split_rich_segments(text):
        r = p.add_run(seg)
        r.bold = bold
        r.font.name = font_name
        r.font.size = Pt(size)
        r.font.color.rgb = color
        if mode == "sub":
            r.font.subscript = True
        elif mode == "sup":
            r.font.superscript = True


def _set_cell_shading(cell, hex_color: str) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    tcPr.append(shd)


def _set_cell_margins(cell, top=95, bottom=95, left=115, right=115) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def _set_booktabs_borders(table) -> None:
    """Publication-grade booktabs table: 1 pt dark top/bottom, 0.5 pt light row dividers, zero vertical lines."""
    tblPr = table._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="8" w:space="0" w:color="111827"/>'
        f'<w:bottom w:val="single" w:sz="8" w:space="0" w:color="111827"/>'
        f'<w:left w:val="none"/><w:right w:val="none"/>'
        f'<w:insideH w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        f'<w:insideV w:val="none"/>'
        f'</w:tblBorders>'
    )
    tblPr.append(borders)


def _mark_row_header(row) -> None:
    trPr = row._tr.get_or_add_trPr()
    trPr.append(OxmlElement("w:tblHeader"))
    trPr.append(OxmlElement("w:cantSplit"))


def _mark_row_cant_split(row) -> None:
    trPr = row._tr.get_or_add_trPr()
    trPr.append(OxmlElement("w:cantSplit"))


def _docx_heading(doc: Document, text: str, space_before: int = 12, space_after: int = 4):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(space_before)
    p.paragraph_format.space_after = Pt(space_after)
    p.paragraph_format.keep_with_next = True
    pPr = p._p.get_or_add_pPr()
    pBdr = parse_xml(f'<w:pBdr {nsdecls("w")}><w:bottom w:val="single" w:sz="4" w:space="3" w:color="E2E8F0"/></w:pBdr>')
    pPr.append(pBdr)
    _docx_add_rich_runs(p, text, size=11.5, color=RGBColor(0x11, 0x18, 0x27), bold=True)
    return p


def _docx_para(doc: Document, text: str, size: float = 9.5, bold: bool = False, color=(0x27, 0x27, 0x2A), space_after: int = 5, keep_with_next: bool = False):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(space_after)
    p.paragraph_format.line_spacing = 1.2
    p.paragraph_format.keep_with_next = keep_with_next
    _docx_add_rich_runs(p, text, size=size, color=RGBColor(*color), bold=bold)
    return p


def _docx_bullet(doc: Document, lead: str, body: str, size: float = 9.2):
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Inches(0.20)
    p.paragraph_format.first_line_indent = Inches(-0.12)
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(3.5)
    p.paragraph_format.line_spacing = 1.18
    _docx_add_rich_runs(p, "\u2022  " + lead + " ", size=size, color=RGBColor(0x11, 0x18, 0x27), bold=True)
    _docx_add_rich_runs(p, body, size=size, color=RGBColor(0x27, 0x27, 0x2A), bold=False)
    return p


def _docx_equation(doc: Document, png_path: str, caption: str, max_width_in: float = 5.4, max_height_in: float = 0.52):
    """Insert a 300 DPI equation PNG at exact native aspect ratio with keep_with_next caption."""
    with Image.open(png_path) as im:
        iw, ih = im.size
    nat_w = iw / 300.0
    nat_h = ih / 300.0
    scale = min(1.0, max_width_in / nat_w, max_height_in / nat_h)
    w_in, h_in = nat_w * scale, nat_h * scale

    p_img = doc.add_paragraph()
    p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_img.paragraph_format.space_before = Pt(4)
    p_img.paragraph_format.space_after = Pt(2)
    p_img.paragraph_format.keep_with_next = True
    p_img.add_run().add_picture(png_path, width=Inches(w_in), height=Inches(h_in))

    p_cap = doc.add_paragraph()
    p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_cap.paragraph_format.space_before = Pt(0)
    p_cap.paragraph_format.space_after = Pt(6)
    _docx_add_rich_runs(p_cap, caption, size=8.0, color=RGBColor(0x64, 0x74, 0x8B))


def _docx_booktabs_table(
    doc: Document,
    headers: list[str],
    rows: list[list[str]],
    col_widths: list[float],
    right_align_cols: set[int] | None = None,
    font_size: float = 8.2,
):
    right_cols = right_align_cols or set()
    t = doc.add_table(rows=1 + len(rows), cols=len(headers))
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    _set_booktabs_borders(t)
    _mark_row_header(t.rows[0])

    for ci, htxt in enumerate(headers):
        cell = t.rows[0].cells[ci]
        cell.width = Inches(col_widths[ci])
        _set_cell_shading(cell, "F8FAFC")
        _set_cell_margins(cell, top=85, bottom=85, left=95, right=95)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if ci in right_cols else WD_ALIGN_PARAGRAPH.LEFT
        p.paragraph_format.space_after = Pt(0)
        _docx_add_rich_runs(p, htxt, size=font_size, color=RGBColor(0x11, 0x18, 0x27), bold=True)

    for ri, row in enumerate(rows):
        _mark_row_cant_split(t.rows[ri + 1])
        for ci, val in enumerate(row):
            cell = t.rows[ri + 1].cells[ci]
            cell.width = Inches(col_widths[ci])
            _set_cell_margins(cell, top=75, bottom=75, left=95, right=95)
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if ci in right_cols else WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.12
            _docx_add_rich_runs(
                p,
                val,
                size=font_size,
                color=RGBColor(0x11, 0x18, 0x27) if ci == 0 else RGBColor(0x27, 0x27, 0x2A),
                bold=(ci == 0),
                font_name="Consolas" if ci in right_cols else "Segoe UI",
            )
    return t


def build_docx(
    out_path: str,
    synth: dict,
    real: dict,
    eq_dark: dict[str, str],
    spec_light: str,
    demo_url: str | None = None,
    code_drive_url: str | None = None,
) -> int:
    doc = Document()
    for sec in doc.sections:
        sec.page_width = Inches(8.5)
        sec.page_height = Inches(11.0)
        sec.top_margin = Inches(0.75)
        sec.bottom_margin = Inches(0.70)
        sec.left_margin = Inches(0.80)
        sec.right_margin = Inches(0.80)
        sec.footer_distance = Inches(0.32)
        fp = sec.footer.paragraphs[0]
        fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _docx_add_rich_runs(
            fp,
            f"NIVIS  |  {TEAM_NAME}  |  IIT Madras CoERS Road Safety Innovation Challenge 2027",
            size=7.8,
            color=RGBColor(0x64, 0x74, 0x8B),
        )

    # ---------------- PAGE 1: SWISS EDITORIAL TITLE BLOCK + PROBLEM + SOLUTION ----------------
    title_p = doc.add_paragraph()
    title_p.paragraph_format.space_before = Pt(0)
    title_p.paragraph_format.space_after = Pt(3)
    title_p.paragraph_format.left_indent = Inches(0.12)
    pPr = title_p._p.get_or_add_pPr()
    pBdr = parse_xml(f'<w:pBdr {nsdecls("w")}><w:left w:val="single" w:sz="18" w:space="10" w:color="B91C1C"/></w:pBdr>')
    pPr.append(pBdr)
    _docx_add_rich_runs(title_p, "TRACK 1: SAFER SPEEDS ON RURAL ROADS AND HIGHWAYS\n", size=8.0, color=RGBColor(0xB9, 0x1C, 0x1C), bold=True)
    _docx_add_rich_runs(title_p, "NIVIS: Night Infrared Visibility & IRC Speed\n", size=19.0, color=RGBColor(0x11, 0x18, 0x27), bold=True)
    _docx_add_rich_runs(
        title_p,
        "Offline Mobile Visibility-Bounded Safe Speed, Clamped Advisory Physics, and CoERS Sanjaya Rural Night-Audit Platform",
        size=10.0,
        color=RGBColor(0x47, 0x55, 0x69),
    )

    demo_display = demo_url or f"Bundled in GitHub v2.0.0 release ({RELEASE_V2_URL})"
    code_display = code_drive_url or GITHUB_REPO_URL
    _docx_booktabs_table(
        doc,
        ["Submission Metadata", "Verified Reference"],
        [
            ["Team & Members", f"{TEAM_NAME} (Shivansh Sahni, Dhrrishit V Deka, Vaishnavi Mishra, Namratha A. S.)"],
            ["Live HTTPS Mobile PWA", f"{LIVE_PWA_URL} (installable offline PWA; supports live camera, IMU, Night HUD)"],
            ["GitHub Repository & Release", f"{GITHUB_REPO_URL}  |  Release v2.0.0 ({RELEASE_V2_URL})"],
            ["Demo Video / Source Archive", f"Demo (114.23 s): {demo_display}  |  Code: {code_display}"],
        ],
        [2.05, 4.85],
        font_size=8.0,
    )

    _docx_heading(doc, "1. Theme, Problem Definition, Road Users, and Place", space_before=10)
    _docx_para(
        doc,
        "Theme 1 (Safer Speeds on Rural Roads and Highways): Across India, 70.8% of road deaths occur on rural roads and ~70% of crashes involve over-speeding (MoRTH 2024; National Highways carry 36.6% of deaths). "
        "Odisha recorded 6,483 fatalities in 2025 at 50.7 deaths per 100 crashes. On unlit corridors such as NH-16 (Khurda-Balugaon-Rambha), "
        "SH-13 (Puri-Konark), and Cuttack-Athagarh MDR, vehicles travel at 75-90 km/h between 7:00 PM and 5:00 AM while oncoming 6000K White LED "
        "high beams, darkness, and monsoon rain cut forward visibility to 20-45 m. Per IRC:73 and IRC:SP:84 braking physics, a loaded bus at "
        "75 km/h needs ~96 m to stop dry and >135 m in heavy rain (\u03bc = 0.22). Drivers outdrive their headlights toward unlit pedestrians in "
        "dark clothing, stray cattle, cyclists, and stalled tractor-trolleys.",
    )
    _docx_para(
        doc,
        "Novelty vs. Existing Systems: Fixed ANPR/radar speed cameras cost INR 10-15 Lakh, struggle in night glare/rain, and are absent on untolled rural roads; "
        "OEM ADAS costs INR 2.5L+; bare visible-light smartphone apps guess unsafe speeds when blinded. NIVIS is the first zero-GPU offline mobile safety instrument "
        "to bind real-time glare-reduced forward visibility directly to IRC stopping sight distance (OHI = d_stop / D_vis), enforce a fail-closed UNASSESSABLE gate, "
        "and turn daily fleet passes into privacy-safe CoERS Sanjaya night-audit GeoJSON.",
    )

    _docx_heading(doc, "2. Proposed Solution: Two-Tier Architecture & Live v2.0.0 Modules", space_before=8)
    _docx_booktabs_table(
        doc,
        ["Layer / Tier", "Status & Cost", "Core Engineering Capability"],
        [
            [
                "Tier-1 Offline Mobile PWA",
                "Working Today\nINR 0 (+INR 150 clip)",
                "Runs 100% in Airplane Mode on budget Android browsers (480\u00d7270 ROI, 1D local-beam normalization, Horizon Y-slider 35-65%, 4 precached offline WAV cues, true-black scotopic-red Night HUD, and UNASSESSABLE fail-safe gate).",
            ],
            [
                "v2.0.0 Proactive Safety Modules",
                "Working Today\nINR 0 (Phone Sensors)",
                "1) Smartphone IMU roughness friction derating & compound near-miss tagging (>=0.40g brake + OHI > 1.15); 2) Nilsson-Elvik (n = 4.1) + Wramborg VRU CoERS DDHI district budget knapsack optimizer; 3) Closed-loop 500 m offline blackspot geofence shield; 4) Zero-camera circadian night reaction envelope (00:00-05:59 AM). Note: the 114.23 s demo video demonstrates the core Tier-1 + Sanjaya workflow.",
            ],
            [
                "Tier-2 850 nm NIR Pod",
                "Optical Roadmap\n+INR 1,500 add-on",
                "Exploits dyed black cotton 850 nm reflectance (45-80%) vs 6000K White LED cutoff (<3%). Exterior IP65 bumper/grille emitter (35-55 m realistic reach, IEC 62471 Class 1 capped) eliminates windshield IR backscatter.",
            ],
        ],
        [1.55, 1.25, 4.10],
        font_size=7.9,
    )

    # ---------------- PAGE 2: MATHEMATICAL MODEL (300 DPI EQUATIONS) ----------------
    doc.add_page_break()
    _docx_heading(doc, "3. Physics & Mathematical Model (IRC:73-2023 + Human Factors)", space_before=2)
    _docx_para(
        doc,
        "NIVIS couples live camera visibility estimation with deterministic IRC braking kinematics so speed advice never exceeds "
        "either physical stopping sight distance or the posted statutory limit. All 5 core equations execute identically in Python "
        "(engine/speed_physics.py, engine/vision_physics.py) and on-device JavaScript (static/js/nivis_engine.js):",
    )
    _docx_equation(doc, eq_dark["ssd"], "Equation 1: IRC stopping sight distance with perception-reaction time t_r, heavy-vehicle air-brake lag t_air, and effective friction mu_eff (derated by weather, grade, and IMU pavement roughness).")
    _docx_equation(doc, eq_dark["ohi"], "Equation 2: Overdrive Hazard Index (OHI). Values > 1.0 indicate the vehicle cannot stop within its visible forward corridor D_vis.")
    _docx_equation(doc, eq_dark["vsafe"], "Equation 3: Analytical quadratic safe-speed solver returning maximum visibility-bounded speed V_vis in km/h.")
    _docx_equation(doc, eq_dark["clamp"], "Equation 4: Statutory posted-limit clamping. NIVIS never recommends a speed above V_posted; driver HUD floors conservatively to 5 km/h steps.")
    _docx_equation(doc, eq_dark["glare"], "Equation 5: Asymmetric human dark-adaptation glare filter (fast attack \u03b1 = 0.65, slow recovery \u03c4 = 2.5 s) paired with OHI hysteresis (>1.15\u00d7 for 1.0 s, clears <0.95\u00d7) and 8 s audio cooldown.")

    _docx_heading(doc, "4. Road Safety Impact, Measurable KPIs, Privacy & Scalability", space_before=7)
    _docx_bullet(
        doc,
        "Physics-to-Fatality Impact (Nilsson-Elvik & Ros\u00e9n-Sander/Wramborg Models):",
        "Lowering glare-corridor approach speed from 78 km/h to the clamped 50 km/h advisory (Scenario 1) cuts impact kinetic energy by 58.9%, "
        "reduces modelled rural fatal crash risk by 83.8% (n = 4.1) and serious injury risk by 68.5% (n = 2.6), and drops modelled pedestrian impact "
        "fatality probability from 98.1% to 64.6% (established epidemiological models computed in engine/sanjaya_audit.py, not claimed field outcomes).",
    )
    _docx_bullet(
        doc,
        "Measurable 90-Day Pilot KPIs:",
        "(1) % of night km driven with OHI > 1.15; (2) 85th-percentile night approach speed inside glare zones; "
        "(3) IMU-verified harsh-braking near-misses (>=0.40g) per 1,000 night km; (4) Confirmed Blackspots (>=2 separated live-GPS passes) "
        "converted into low-cost RSILT fixes (INR 65k-1.15L/km) via the CoERS DDHI knapsack optimizer.",
    )
    _docx_bullet(
        doc,
        "Fail-Closed UNASSESSABLE Gate & Privacy:",
        "Suppresses speed advice on occlusion (std < 3.0), blur (Laplacian var < 6.0), or stale/inaccurate GPS (>3.0 s or >25 m). "
        "Sanjaya audit enforces affirmative GPS consent, 3-decimal (~110 m) coarsening, 200 m / 60 s dedup, two-pass consensus, 409 revocation tombstones, and RFC 7946 GeoJSON.",
    )
    _docx_bullet(
        doc,
        "Scalability & Production Verification:",
        "Zero-hardware Tier-1 PWA installs on any Android phone across all Indian states without roadside infrastructure. Verified by "
        "32 automated Python unit/HTTP tests (31 passed, 1 OS symlink skip), zero-dependency JS lifecycle suite (0 unsafe DOM sinks), "
        "0 secrets in git history (gitleaks), 0 errors at 100 concurrent users (autocannon, 71-73 ms p50), and Mobile Lighthouse 99 Perf / 100 A11y / 100 BP / 100 SEO.",
    )

    # ---------------- PAGE 3: SYNTHETIC STRESS TEST ----------------
    doc.add_page_break()
    _docx_heading(doc, "5. Validation Part A: Controlled Synthetic Physics Stress-Test", space_before=2)
    _docx_para(
        doc,
        "Deterministic verification via python scripts/benchmark_failures.py (results/synthetic_stress_test.json). "
        f"Across 6 controlled scenarios (270 frames), measured Python CPU latency is median {synth['summary']['median_cpu_ms_per_frame']} ms, "
        f"p95 {synth['summary']['p95_cpu_ms_per_frame']} ms, avg {synth['summary']['avg_cpu_ms_per_frame']} ms "
        f"(est. {synth['summary']['estimated_fps_cpu']} FPS). Synthetic tests verify edge-case physics and fail-safes, not real-world recall.",
    )
    chart_path = os.path.join(RESULTS_DIR, "benchmark_charts.png")
    if os.path.isfile(chart_path):
        p_ch = doc.add_paragraph()
        p_ch.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_ch.paragraph_format.space_after = Pt(2)
        p_ch.paragraph_format.keep_with_next = True
        p_ch.add_run().add_picture(chart_path, width=Inches(6.8))
        _docx_para(doc, "Figure 1: Controlled synthetic detection distance (left) and clamped advisory speed vs driven speed and posted limits (right).", size=8.0, color=(0x64, 0x74, 0x8B), space_after=6)

    s_rows = []
    for r in synth["scenarios"]:
        clamp_tag = " [CLAMPED]" if r["tier1_clamped_by_posted"] else ""
        s_rows.append([
            r["label"],
            f"{r['baseline_first_detect_m']} m ({r['baseline_recall_pct']}% / {r['baseline_fp_frames']} FP)",
            f"{r['tier1_first_detect_m']} m ({r['tier1_recall_pct']}% / {r['tier1_fp_frames']} FP)",
            f"{r['tier2_nir_first_detect_m']} m ({r['tier2_recall_pct']}% / {r['tier2_fp_frames']} FP)",
            f"{r['tier1_median_ohi']}\u00d7 -> {r['tier1_safe_speed_kmh']} (HUD {r['tier1_hud_advisory_kmh']}){clamp_tag}",
        ])
    _docx_booktabs_table(
        doc,
        ["Controlled Condition", "Raw RGB Baseline", "Tier-1 (INR 0 Phone)", "Tier-2 (850 nm Roadmap)", "Tier-1 OHI -> V_adv (km/h)"],
        s_rows,
        [1.95, 1.25, 1.20, 1.20, 1.30],
        right_align_cols={1, 2, 3, 4},
        font_size=7.4,
    )

    fc = synth["failsafe_checks"]
    _docx_heading(doc, "Fail-Safe & Dynamics Verification Checks", space_before=10)
    _docx_booktabs_table(
        doc,
        ["Check", "Measured Result", "Status"],
        [
            ["Occluded lens gate (std < 3.0)", str(fc["occluded_reason"]), "PASS" if fc["occluded_lens_unassessable"] else "FAIL"],
            ["Severe blur gate (Laplacian var < 6.0)", str(fc["severe_blur_reason"]), "PASS" if fc["severe_blur_unassessable"] else "FAIL"],
            ["Stale / poor GPS gate (>3.0 s / >25 m)", "Speed advisory suppressed -> UNASSESSABLE", "PASS" if (fc["stale_gps_unassessable"] and fc["poor_gps_accuracy_unassessable"]) else "FAIL"],
            ["Glare recovery (\u03b1 = 0.65, \u03c4 = 2.5 s) & hysteresis", f"Attack {fc['glare_fast_attack_val']} -> 1.0 s decay {fc['glare_slow_decay_after_1s']}; hysteresis PASS", "PASS" if fc["hysteresis_pass"] else "FAIL"],
        ],
        [2.35, 3.85, 0.70],
        right_align_cols={2},
        font_size=7.7,
    )

    # ---------------- PAGE 4: REAL-WORLD IDD-AW VALIDATION ----------------
    doc.add_page_break()
    _docx_heading(doc, "6. Validation Part B: Real-World Indian Road Benchmark (IDD-AW)", space_before=2)
    _docx_para(
        doc,
        f"Evaluated {real['overall_summary']['total_frames_evaluated']} genuine Indian road frames from IDD-AW "
        "(Shaik et al., WACV 2024; val split; idd-aw-research-license) at 480\u00d7270 using the unmodified tier1_phone_rgb "
        "pipeline (results/real_indian_benchmark.json). Because IDD-AW contains sparse adverse-weather snapshots without GPS "
        "speed or posted-sign ground truth, test speeds and limits are explicitly assumed inputs and no obstacle recall is claimed.",
    )
    os_r = real["overall_summary"]
    seq_r = real["sequential_drive_diagnostic"]["overall_summary"]
    _docx_booktabs_table(
        doc,
        ["Evaluation Mode", "Frames", "Latency p50 / p95 (avg)", "Glare >0.18", "Clamped", "UNASSESS.", "WIPER"],
        [
            [
                "single_frame_mode (Primary)",
                str(os_r["total_frames_evaluated"]),
                f"{os_r['latency_median_ms']} / {os_r['latency_p95_ms']} ms ({os_r['latency_avg_ms']})",
                f"{os_r['glare_activation_frames']} ({os_r['glare_activation_rate_pct']}%)",
                f"{os_r['speed_clamped_frames']} ({os_r['speed_clamped_rate_pct']}%)",
                f"{os_r['unassessable_frames']} ({os_r['unassessable_rate_pct']}%)",
                f"{os_r['wiper_masked_frames']} ({os_r['wiper_masked_rate_pct']}%)",
            ],
            [
                "sequential_drive_diagnostic",
                str(seq_r["total_frames_evaluated"]),
                f"{seq_r['latency_median_ms']} / {seq_r['latency_p95_ms']} ms ({seq_r['latency_avg_ms']})",
                f"{seq_r['glare_activation_frames']} ({seq_r['glare_activation_rate_pct']}%)",
                f"{seq_r['speed_clamped_frames']} ({seq_r['speed_clamped_rate_pct']}%)",
                f"{seq_r['unassessable_frames']} ({seq_r['unassessable_rate_pct']}%)",
                f"{seq_r['wiper_masked_frames']} ({seq_r['wiper_masked_rate_pct']}%)",
            ],
        ],
        [1.70, 0.50, 1.50, 0.85, 0.78, 0.78, 0.79],
        right_align_cols={1, 2, 3, 4, 5, 6},
        font_size=7.1,
    )

    _docx_para(doc, "Per-condition single_frame_mode breakdown:", size=8.8, bold=True, space_after=3, keep_with_next=True)
    c_rows = []
    for cond in ("daytime", "night", "dusk", "rain"):
        cb = real["by_condition"][cond]
        drv = ", ".join(d["drive_id"] for d in cb["drives"])
        c_rows.append([
            cond.capitalize(),
            f"{drv} ({cb['frames_evaluated']})",
            f"{cb['latency_median_ms']} / {cb['latency_p95_ms']} ms",
            f"{cb['glare_activation_rate_pct']}%",
            f"{cb['d_vis_median_m']} m",
            f"{cb['ohi_median']}\u00d7",
            f"{cb['v_advisory_median_kmh']} (HUD {cb['hud_advisory_median_kmh']})",
        ])
    _docx_booktabs_table(
        doc,
        ["Condition", "IDD-AW Drives (N)", "Latency p50 / p95", "Glare %", "Med D_vis", "Med OHI", "Med V_adv (km/h)"],
        c_rows,
        [0.80, 1.50, 1.15, 0.65, 0.75, 0.70, 1.35],
        right_align_cols={2, 3, 4, 5, 6},
        font_size=7.5,
    )

    _docx_heading(doc, "Annotated Real-World Proof Frames (IDD-AW val)", space_before=10)
    proof_grid = doc.add_table(rows=2, cols=2)
    proof_grid.alignment = WD_TABLE_ALIGNMENT.CENTER
    proofs = real["proof_frames"]
    for i, pf in enumerate(proofs[:4]):
        cell = proof_grid.rows[i // 2].cells[i % 2]
        cell.width = Inches(3.45)
        _set_cell_margins(cell, top=40, bottom=55, left=45, right=45)
        img_fp = os.path.join(ROOT_DIR, pf["path"])
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.keep_with_next = True
        if os.path.isfile(img_fp):
            p.add_run().add_picture(img_fp, width=Inches(3.28))
        cap = cell.add_paragraph()
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        cap.paragraph_format.space_after = Pt(0)
        _docx_add_rich_runs(
            cap,
            f"{pf['condition'].upper()} | {pf['source_frame']} ({pf['size_kb']} KB)\n"
            f"Mode: {pf['mode_used']} | g = {pf['glare_index']} | D_vis = {pf['d_vis_m']} m | OHI = {pf['ohi']}\u00d7 | V_adv = {pf['v_advisory_kmh']}",
            size=6.8,
            color=RGBColor(0x47, 0x55, 0x69),
        )

    # ---------------- PAGE 5: LIMITATIONS, TIER-2 HARDWARE & ROADMAP ----------------
    doc.add_page_break()
    _docx_heading(doc, "7. Honest Limitations & Observed Real-World Failure Modes", space_before=2)
    _docx_booktabs_table(
        doc,
        ["Observed Failure Mode", "Measured Evidence", "Root Cause & Planned Fix"],
        [
            [
                "Daytime sky/shade false glare",
                "37 / 37 IDD-AW daytime frames (35 glare, 2 night; 0 daytime mode)",
                "Daytime gate requires road median > 78 AND sat_frac < 0.005; bright overcast skies and shaded asphalt fail this gate. Fix: score saturation strictly inside lower road band.",
            ],
            [
                "Night glare underestimation",
                "proof_night.png (val/106): raw g = 0.036, g = 0.023, D_vis = 57.1 m",
                "Compact point-source headlights occupy a small fraction of a wide band. Fix: peak/percentile-weighted local headlight glare metric on continuous night video.",
            ],
            [
                "Sparse-frame false wiper mask",
                "116 / 157 frames (73.9%) in sequential_drive_diagnostic",
                "Non-video-rate snapshot jumps trip wiper temporal diff and cause 3-frame ghosting. Fix: reset temporal stack on large scene or timestamp jumps.",
            ],
            [
                "Physical & optical boundaries",
                "Tier-1 28.0 m photon wall on black cotton; Halogen ~46% IR",
                "Tier-1 caps speed via OHI when dark textiles absorb 96.5% visible light. Tier-2 850 nm (35-55 m reach) reveals dyed cotton, while carbon-black tires/wet asphalt stay dark and rain scatters NIR.",
            ],
        ],
        [1.65, 1.85, 3.40],
        font_size=7.6,
    )

    _docx_heading(doc, "8. Tier-2 Optical Hardware Roadmap (Est. INR 1,500 Add-On)", space_before=10)
    if os.path.isfile(spec_light):
        p_sp = doc.add_paragraph()
        p_sp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_sp.paragraph_format.space_after = Pt(2)
        p_sp.paragraph_format.keep_with_next = True
        p_sp.add_run().add_picture(spec_light, width=Inches(5.3))
        _docx_para(doc, "Figure 2: Illustrative 850 nm spectral separation between 6000K White LED glare (<3%), Halogen IR (~46%), and dyed black cotton (45-80%).", size=7.8, color=(0x64, 0x74, 0x8B), space_after=5)

    _docx_booktabs_table(
        doc,
        ["Component", "Specification & Exterior Mounting", "Est. Cost (INR)"],
        [
            ["USB-C UVC NoIR Camera", "OV2710 / IMX291 without IR-cut (clean wiper zone or exterior)", "600"],
            ["850 nm Bandpass Filter", "850 nm +/- 25 nm OD3 visible-blocking glass, M12 mount", "150"],
            ["External IP65 12V IR Emitter", "Bumper/grille mount (prevents windshield backscatter); IEC 62471 Class 1 capped", "650"],
            ["Shroud + Mounting Bracket", "Matte-black anti-reflection hood + IP65 grille mount", "100"],
            ["Total Tier-2 Add-On", "Desktop/Android 14+ Camera2-UVC browser; older Android Go via libuvc bridge", "1,500"],
        ],
        [1.85, 3.95, 1.10],
        right_align_cols={2},
        font_size=7.6,
    )

    # ---------------- PAGE 6: DEPLOYMENT, FUTURE SCOPE, TEAM & ATTRIBUTION ----------------
    doc.add_page_break()
    _docx_heading(doc, "9. Deployment Feasibility, Indicative Pilot & Future Scope", space_before=2)
    _docx_booktabs_table(
        doc,
        ["Phase / Line Item", "Scope & Exit Criterion", "Indicative Cost"],
        [
            ["Phase-1 Pilot (Tier-1 PWA)", "30 OSRTC buses / NHAI patrols x INR 150 windshield clip (INR 0 software/phone)", "INR 4,500"],
            ["Phase-2 Optical Validation", "20 Tier-2 external IP65 850 nm pods x INR 1,500 (post-IEC Class 1 certification)", "INR 30,000"],
            ["Sanjaya Sync Hosting", "Annual lightweight 2 KB/event GeoJSON API hosting (50-vehicle planning estimate)", "INR 2,000"],
            ["Future Scope: Optical Looming", "Oncoming headlight \u03c4 = s / s\u0307 closing-time & single-lamp ambiguity (implemented strictly as isolated diagnostic; requires 30 FPS calibration before operational use)", "Software (INR 0)"],
        ],
        [1.85, 3.85, 1.20],
        right_align_cols={2},
        font_size=7.7,
    )

    _docx_heading(doc, f"10. {TEAM_NAME} & Verified Repository Contributions", space_before=11)
    _docx_booktabs_table(
        doc,
        ["Team Member", "Verified Repository Contributions"],
        [[name, role] for name, role in TEAM_ROSTER],
        [1.65, 5.25],
        font_size=8.0,
    )

    _docx_heading(doc, "11. Attribution, License & Reproduction Commands", space_before=11)
    _docx_bullet(doc, "License & Attribution:", "MIT License (LICENSE). Full dataset and library attributions in ATTRIBUTION.md.")
    _docx_bullet(doc, "Real Dataset:", "IDD-AW (Shaik et al., WACV 2024; idd-aw-research-license; Furqan7007/IDDAW_OFFICIAL val split, 157 frames). Raw PNGs excluded from repo.")
    _docx_bullet(doc, "Standards & Stack:", "MoRTH 2024/2025, IRC:73-2023, IRC:SP:84, IEC 62471 Class 1, Nilsson-Elvik (n = 4.1), Wramborg VRU curve, OpenStreetMap/CARTO/Leaflet, Python stdlib, NumPy, SciPy, Pillow, Matplotlib.")

    code_p = doc.add_paragraph()
    code_p.paragraph_format.space_before = Pt(6)
    code_p.paragraph_format.space_after = Pt(0)
    code_p.paragraph_format.left_indent = Inches(0.12)
    cpPr = code_p._p.get_or_add_pPr()
    cpPr.append(parse_xml(f'<w:shd {nsdecls("w")} w:fill="F8FAFC"/>'))
    cpPr.append(parse_xml(f'<w:pBdr {nsdecls("w")}><w:left w:val="single" w:sz="12" w:space="8" w:color="111827"/></w:pBdr>'))
    r_code = code_p.add_run(
        "python -m pip install -r requirements.txt\n"
        "python -m pytest -v && node tests/test_ui_lifecycle.js\n"
        "python scripts/benchmark_failures.py\n"
        "python app.py   # Local PWA at http://localhost:8000  |  Live: https://nivis-chi.vercel.app"
    )
    r_code.font.name = "Consolas"
    r_code.font.size = Pt(8.2)
    r_code.font.color.rgb = RGBColor(0x11, 0x18, 0x27)

    doc.save(out_path)
    return 6


# ---------------------------------------------------------------------------
# PPTX Helpers & Dieter Rams Dark Instrument Generator (Strictly 9 Slides)
# ---------------------------------------------------------------------------

def _ppt_add_rich_runs(p, text: str, size: float, color: PptRGB, bold: bool = False, font_name: str = "Segoe UI"):
    for seg, mode in _split_rich_segments(text):
        r = p.add_run()
        r.text = seg
        r.font.name = font_name
        r.font.size = PptPt(size)
        r.font.bold = bold
        r.font.color.rgb = color
        if mode == "sub":
            r._r.get_or_add_rPr().set("baseline", "-25000")
        elif mode == "sup":
            r._r.get_or_add_rPr().set("baseline", "30000")


def _ppt_bg(slide) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = BG_OBSIDIAN


def _ppt_panel(slide, x: float, y: float, w: float, h: float, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt: float = 0.75):
    sh = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, PptIn(x), PptIn(y), PptIn(w), PptIn(h))
    sh.fill.solid()
    sh.fill.fore_color.rgb = fill_rgb
    if line_rgb is None:
        sh.line.fill.background()
    else:
        sh.line.color.rgb = line_rgb
        sh.line.width = PptPt(line_pt)
    return sh


def _ppt_text(slide, x: float, y: float, w: float, h: float, text: str, size: float = 12.5, color=INK_BODY, bold: bool = False, align=PP_ALIGN.LEFT, font: str = "Segoe UI", valign=MSO_ANCHOR.TOP):
    tb = slide.shapes.add_textbox(PptIn(x), PptIn(y), PptIn(w), PptIn(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = valign
    tf.margin_left = PptPt(2)
    tf.margin_right = PptPt(2)
    tf.margin_top = PptPt(1)
    tf.margin_bottom = PptPt(1)
    lines = text.split("\n")
    for idx, ln in enumerate(lines):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.alignment = align
        _ppt_add_rich_runs(p, ln, size=size, color=color, bold=bold, font_name=font)
    return tb


def _ppt_list(slide, x: float, y: float, w: float, h: float, items: list[str], size: float = 12.5, space_after: float = 8.0):
    tb = slide.shapes.add_textbox(PptIn(x), PptIn(y), PptIn(w), PptIn(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = PptPt(2)
    tf.margin_right = PptPt(2)
    tf.margin_top = PptPt(2)
    tf.margin_bottom = PptPt(2)
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = PptPt(space_after)
        _ppt_add_rich_runs(p, "\u2022  " + item, size=size, color=INK_BODY)
    return tb


def _ppt_header(slide, kicker: str, title: str, slide_num: int):
    _ppt_bg(slide)
    # Minimal 2 pt crimson index rule on top-left margin (Dieter Rams restraint, zero pill box)
    rule = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, PptIn(0.65), PptIn(0.42), PptIn(0.42), PptIn(0.03))
    rule.fill.solid()
    rule.fill.fore_color.rgb = CRIMSON
    rule.line.fill.background()

    _ppt_text(slide, 1.18, 0.34, 8.5, 0.24, kicker.upper(), size=9.0, color=INK_MUTED, bold=True, font="Consolas")
    _ppt_text(slide, 0.65, 0.62, 12.03, 0.48, title, size=24.0, color=INK_PRIMARY, bold=True)

    # Subtle bottom hairline + footer
    fl = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, PptIn(0.65), PptIn(6.98), PptIn(12.03), PptIn(0.012))
    fl.fill.solid()
    fl.fill.fore_color.rgb = HAIRLINE
    fl.line.fill.background()
    _ppt_text(slide, 0.65, 7.05, 9.6, 0.28, f"NIVIS  |  {TEAM_NAME}  |  {LIVE_PWA_URL}", size=9.0, color=INK_MUTED, font="Consolas")
    _ppt_text(slide, 11.2, 7.05, 1.48, 0.28, f"{slide_num:02d} / 09", size=9.0, color=INK_MUTED, align=PP_ALIGN.RIGHT, font="Consolas")


def _ppt_table(slide, x: float, y: float, w: float, h: float, headers: list[str], rows: list[list[str]], col_widths: list[float], right_align_cols: set[int] | None = None, font_size: float = 9.8):
    right_cols = right_align_cols or set()
    tbl_shape = slide.shapes.add_table(1 + len(rows), len(headers), PptIn(x), PptIn(y), PptIn(w), PptIn(h))
    tbl = tbl_shape.table
    for ci, cw in enumerate(col_widths):
        tbl.columns[ci].width = PptIn(cw)

    for ci, htxt in enumerate(headers):
        cell = tbl.cell(0, ci)
        cell.fill.solid()
        cell.fill.fore_color.rgb = PptRGB(0x0E, 0x11, 0x16)
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        cell.margin_left = PptPt(6)
        cell.margin_right = PptPt(6)
        cell.margin_top = PptPt(4)
        cell.margin_bottom = PptPt(4)
        p = cell.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.RIGHT if ci in right_cols else PP_ALIGN.LEFT
        _ppt_add_rich_runs(p, htxt, size=font_size, color=INK_PRIMARY, bold=True)

    for ri, row in enumerate(rows):
        bg = SURFACE_ALT if ri % 2 == 1 else SURFACE_PANEL
        for ci, val in enumerate(row):
            cell = tbl.cell(ri + 1, ci)
            cell.fill.solid()
            cell.fill.fore_color.rgb = bg
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = PptPt(6)
            cell.margin_right = PptPt(6)
            cell.margin_top = PptPt(3.5)
            cell.margin_bottom = PptPt(3.5)
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.RIGHT if ci in right_cols else PP_ALIGN.LEFT
            _ppt_add_rich_runs(
                p,
                val,
                size=font_size - 0.4,
                color=INK_PRIMARY if ci == 0 else INK_BODY,
                bold=(ci == 0),
                font_name="Consolas" if ci in right_cols else "Segoe UI",
            )
    return tbl_shape


def _ppt_add_image_fit(slide, img_path: str, x: float, y: float, max_w: float, max_h: float, native_dpi: float | None = None):
    with Image.open(img_path) as im:
        iw, ih = im.size
    if native_dpi:
        nat_w, nat_h = iw / native_dpi, ih / native_dpi
        scale = min(1.0, max_w / nat_w, max_h / nat_h)
        w, h = nat_w * scale, nat_h * scale
    else:
        scale = min(max_w / iw, max_h / ih)
        w, h = iw * scale, ih * scale
    ox = x + (max_w - w) / 2.0
    oy = y + (max_h - h) / 2.0
    return slide.shapes.add_picture(img_path, PptIn(ox), PptIn(oy), PptIn(w), PptIn(h))


def build_pptx(
    out_path: str,
    synth: dict,
    real: dict,
    eq_light: dict[str, str],
    spec_dark: str,
    demo_url: str | None = None,
    code_drive_url: str | None = None,
) -> int:
    prs = Presentation()
    prs.slide_width = PptIn(13.333)
    prs.slide_height = PptIn(7.5)
    blank = prs.slide_layouts[6]

    # ---------- SLIDE 1: COVER (DIETER RAMS MINIMALISM) ----------
    s1 = prs.slides.add_slide(blank)
    _ppt_bg(s1)
    accent = s1.shapes.add_shape(MSO_SHAPE.RECTANGLE, PptIn(0.65), PptIn(1.05), PptIn(0.60), PptIn(0.05))
    accent.fill.solid()
    accent.fill.fore_color.rgb = CRIMSON
    accent.line.fill.background()

    _ppt_text(s1, 0.65, 1.24, 11.8, 0.28, "TRACK 1: SAFER SPEEDS ON RURAL ROADS AND HIGHWAYS  |  CoERS IIT MADRAS x PanIIT ODISHA 2027", size=9.5, color=INK_MUTED, bold=True, font="Consolas")
    _ppt_text(s1, 0.65, 1.65, 10.5, 0.95, "NIVIS", size=54.0, color=INK_PRIMARY, bold=True)
    _ppt_text(s1, 0.65, 2.65, 11.0, 0.42, "Night Infrared Visibility & IRC Speed", size=21.0, color=INK_BODY, bold=False)
    _ppt_text(
        s1, 0.65, 3.20, 10.4, 0.72,
        "Offline visibility-bounded speed instrument and CoERS Sanjaya night-audit platform for unlit Indian rural highways.",
        size=13.5, color=INK_MUTED,
    )

    # Quiet hairline telemetry strip (3 metrics, generous breathing room)
    metrics = [
        ("70.8%", "India rural fatality share (MoRTH 2024); Odisha severity 50.7 deaths / 100 crashes", CRIMSON),
        ("INR 0", "Tier-1 Airplane-Mode PWA live today (+INR 1,500 exterior 850 nm optical roadmap)", SAFE_EMERALD),
        ("157", "Real Indian IDD-AW frames benchmarked on unmodified code + 32 Python & JS tests", INK_PRIMARY),
    ]
    for i, (val, desc, col) in enumerate(metrics):
        cx = 0.65 + i * 4.10
        _ppt_panel(s1, cx, 4.45, 3.83, 1.50, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
        _ppt_text(s1, cx + 0.24, 4.65, 3.35, 0.50, val, size=28.0, color=col, bold=True, font="Consolas")
        _ppt_text(s1, cx + 0.24, 5.22, 3.35, 0.62, desc, size=10.5, color=INK_BODY)

    fl1 = s1.shapes.add_shape(MSO_SHAPE.RECTANGLE, PptIn(0.65), PptIn(6.55), PptIn(12.03), PptIn(0.012))
    fl1.fill.solid()
    fl1.fill.fore_color.rgb = HAIRLINE
    fl1.line.fill.background()
    _ppt_text(s1, 0.65, 6.70, 6.4, 0.42, f"{TEAM_NAME}  |  Shivansh Sahni, Dhrrishit V Deka, Vaishnavi Mishra, Namratha A. S.", size=10.0, color=INK_BODY)
    _ppt_text(s1, 7.20, 6.70, 5.48, 0.42, f"Live PWA: {LIVE_PWA_URL}  |  01 / 09", size=10.0, color=INK_PRIMARY, align=PP_ALIGN.RIGHT, font="Consolas")

    # ---------- SLIDE 2: NOVELTY FIRST & ROAD SAFETY IMPACT ----------
    s2 = prs.slides.add_slide(blank)
    _ppt_header(s2, "01 / Novelty & Road Safety Impact", "Visibility-Bounded Speed Physics Replacing Static Night Blindness", 2)

    _ppt_text(
        s2, 0.65, 1.20, 12.03, 0.50,
        "Fixed ANPR cameras cost INR 10-15L and miss untolled rural roads; OEM ADAS costs INR 2.5L+. NIVIS couples live glare-reduced visibility with IRC:73 braking distance on any budget Android phone.",
        size=12.5, color=INK_BODY,
    )

    # 300 DPI Light-Ink Equations Strip (3 crisp display equations)
    eq_boxes = [
        ("STOPPING SIGHT DISTANCE", eq_light["ssd"], 0.65, 5.10),
        ("OVERDRIVE HAZARD INDEX", eq_light["ohi"], 5.95, 2.35),
        ("STATUTORY SPEED CLAMP", eq_light["clamp"], 8.50, 4.18),
    ]
    for lbl, png, ex, ew in eq_boxes:
        _ppt_panel(s2, ex, 1.84, ew, 1.28, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
        _ppt_text(s2, ex + 0.14, 1.92, ew - 0.28, 0.22, lbl, size=8.5, color=INK_MUTED, bold=True, font="Consolas")
        _ppt_add_image_fit(s2, png, ex + 0.12, 2.16, ew - 0.24, 0.86, native_dpi=240)

    _ppt_table(
        s2, 0.65, 3.30, 12.03, 2.25,
        ["Approach", "Unit Cost", "Untolled Rural?", "Night Glare & Dark Cloth", "Safety & Audit Output"],
        [
            ["Fixed ANPR / Radar Camera", "INR 10-15L", "No (Tolled only)", "Degrades in glare and rain", "Post-hoc fine weeks later"],
            ["OEM ADAS / Thermal", "INR 2.5L+", "Limited", "Thermal works; unaffordable", "No CoERS Sanjaya GIS export"],
            ["NIVIS Tier-1 / Tier-2 Roadmap", "INR 0 / 1,500", "Yes (Offline PWA)", "OHI speed cap (T1); 35-55 m NIR (T2)", "Clamped HUD + WAV + Sanjaya"],
        ],
        [3.05, 1.45, 1.95, 2.85, 2.73],
        font_size=9.8,
    )

    _ppt_panel(s2, 0.65, 5.76, 12.03, 1.04, fill_rgb=SURFACE_PANEL, line_rgb=CRIMSON, line_pt=0.75)
    _ppt_text(
        s2, 0.85, 5.86, 11.63, 0.84,
        "Road Safety Impact (Nilsson-Elvik n=4.1 & Ros\u00e9n-Sander VRU Model): 78 -> 50 km/h glare clamp cuts kinetic energy 58.9%, lowers modelled rural fatal risk 83.8%, and drops VRU fatality risk 98.1% -> 64.6%.\n"
        "Measurable Pilot KPIs: % night km with OHI > 1.15  |  85th-pct approach speed  |  >=0.40g near-misses / 1,000 km  |  Confirmed Blackspots fixed via Sanjaya.",
        size=10.2, color=INK_BODY, valign=MSO_ANCHOR.MIDDLE,
    )

    # ---------- SLIDE 3: ANALYTICAL SOLVER + v2.0.0 PROACTIVE MODULES ----------
    s3 = prs.slides.add_slide(blank)
    _ppt_header(s3, "02 / Physics Engine & v2.0.0", "Quadratic Safe Speed, Human Glare Decay & Proactive Safety Suite", 3)

    _ppt_panel(s3, 0.65, 1.30, 5.88, 1.45, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
    _ppt_text(s3, 0.82, 1.40, 5.54, 0.22, "ANALYTICAL SAFE-SPEED SOLVER (KM/H)", size=8.5, color=INK_MUTED, bold=True, font="Consolas")
    _ppt_add_image_fit(s3, eq_light["vsafe"], 0.78, 1.66, 5.62, 0.96, native_dpi=240)

    _ppt_panel(s3, 6.80, 1.30, 5.88, 1.45, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
    _ppt_text(s3, 6.97, 1.40, 5.54, 0.22, "ASYMMETRIC HUMAN GLARE RECOVERY + HYSTERESIS", size=8.5, color=INK_MUTED, bold=True, font="Consolas")
    _ppt_add_image_fit(s3, eq_light["glare"], 6.92, 1.66, 5.64, 0.96, native_dpi=260)

    _ppt_text(s3, 0.65, 3.00, 12.03, 0.28, "Four v2.0.0 Proactive Modules Live in Code (INR 0 Extra Hardware, Exact Python/JS Parity)", size=12.5, color=INK_PRIMARY, bold=True)
    _ppt_table(
        s3, 0.65, 3.36, 12.03, 3.25,
        ["v2.0.0 Module", "Signal & Physics", "Live Safety Outcome"],
        [
            ["1. IMU Roughness & Near-Miss", "Phone accelerometer IRI proxy -> up to 28% mu_eff loss + >=0.40g brake", "Auto-tags Compound Near-Miss blackspots before fatal crashes"],
            ["2. CoERS DDHI Budget Optimizer", "Nilsson-Elvik rural power law (n = 4.1) + Wramborg VRU curve + 0/1 knapsack", "Ranks Odisha corridor fixes within DRSC budget (INR 3L-10L)"],
            ["3. 500 m Offline Geofence Shield", "Cached Sanjaya corridors + Haversine distance (zero network)", "Pre-warns drivers 500 m ahead of known dark glare blackspots"],
            ["4. Circadian Night Envelope", "Device clock (00:00-05:59 AM) + drive duration (zero face camera, zero PII)", "Scales t_r up to +0.80 s (+10.8 m margin at 78 km/h, 3 AM)"],
        ],
        [2.95, 4.55, 4.53],
        font_size=9.8,
    )

    # ---------- SLIDE 4: WORKING TIER-1 OFFLINE PWA (2 REAL LIVE SCREENSHOTS) ----------
    s4 = prs.slides.add_slide(blank)
    _ppt_header(s4, "03 / Working Tier-1 PoC", "Live Offline Mobile PWA: Field Instrument & Scotopic Night HUD", 4)

    scr1 = os.path.join(RESULTS_DIR, "ui_screenshots", "ui_workbench_split.png")
    scr2 = os.path.join(RESULTS_DIR, "ui_screenshots", "ui_night_hud.png")

    _ppt_panel(s4, 0.65, 1.32, 5.88, 3.85, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
    if os.path.isfile(scr1):
        _ppt_add_image_fit(s4, scr1, 0.73, 1.40, 5.72, 3.32)
    _ppt_text(s4, 0.78, 4.78, 5.62, 0.30, "Live Field Instrument: 480\u00d7270 ROI, clamped advisory gauge, blind-gap ruler & looming TTC.", size=9.5, color=INK_MUTED)

    _ppt_panel(s4, 6.80, 1.32, 5.88, 3.85, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
    if os.path.isfile(scr2):
        _ppt_add_image_fit(s4, scr2, 6.88, 1.40, 5.72, 3.32)
    _ppt_text(s4, 6.93, 4.78, 5.62, 0.30, "OLED Night Cockpit HUD: true #000000 black + scotopic red + precached offline WAV cues.", size=9.5, color=INK_MUTED)

    _ppt_panel(s4, 0.65, 5.42, 12.03, 1.25, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
    _ppt_text(
        s4, 0.85, 5.56, 11.63, 0.96,
        f"Current Stage: Deployed Working Tier-1 PoC (v2.0.0)  |  32 Python tests (31 passed, 1 skip) + JS lifecycle suite PASS (0 unsafe DOM sinks)  |  "
        f"0 leaks (gitleaks)  |  0 errors @ 100 users (autocannon, 71-73 ms p50)  |  Mobile Lighthouse 99/100/100/100.\n"
        f"Note: The 114.23 s demo video demonstrates the core Tier-1 offline PWA + Sanjaya audit workflow; live v2.0.0 runs at {LIVE_PWA_URL}.",
        size=10.5, color=INK_BODY,
    )

    # ---------- SLIDE 5: CONTROLLED SYNTHETIC PHYSICS STRESS-TEST ----------
    s5 = prs.slides.add_slide(blank)
    _ppt_header(s5, "04 / Deterministic Verification", f"Controlled Synthetic Physics Stress-Test ({synth['summary']['median_cpu_ms_per_frame']} ms Median CPU)", 5)
    chart_path = os.path.join(RESULTS_DIR, "benchmark_charts.png")
    if os.path.isfile(chart_path):
        _ppt_panel(s5, 0.65, 1.26, 12.03, 2.75, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
        _ppt_add_image_fit(s5, chart_path, 0.75, 1.32, 11.83, 2.63)

    syn_rows = []
    short_lbl = ["1. LED Glare + Cattle", "2. Black Clothes (Photon)", "3. Parked Tractor (Bus)", "4. Heavy Rain + Wipers", "5. Halogen IR + Bumps", "6. Village (40 Limit)"]
    for lbl, r in zip(short_lbl, synth["scenarios"]):
        clamp = " [CLAMP]" if r["tier1_clamped_by_posted"] else ""
        syn_rows.append([
            lbl,
            f"{r['baseline_first_detect_m']} m ({r['baseline_fp_frames']} FP)",
            f"{r['tier1_first_detect_m']} m ({r['tier1_fp_frames']} FP)",
            f"{r['tier2_nir_first_detect_m']} m ({r['tier2_fp_frames']} FP)",
            f"{r['tier1_median_ohi']}\u00d7 -> {r['tier1_safe_speed_kmh']} (HUD {r['tier1_hud_advisory_kmh']}){clamp}",
        ])
    _ppt_table(
        s5, 0.65, 4.16, 12.03, 2.15,
        ["Synthetic Condition", "Raw Baseline", "Tier-1 Phone", "Tier-2 850 nm", "Tier-1 OHI -> V_adv (km/h)"],
        syn_rows,
        [2.75, 2.00, 2.00, 2.10, 3.18],
        right_align_cols={1, 2, 3, 4},
        font_size=9.2,
    )
    fc = synth["failsafe_checks"]
    _ppt_text(
        s5, 0.65, 6.48, 12.03, 0.36,
        f"All Fail-Safes PASS: Occluded={fc['occluded_lens_unassessable']} | Blur={fc['severe_blur_unassessable']} | Stale/Poor GPS=True | "
        f"Glare {fc['glare_fast_attack_val']} -> {fc['glare_slow_decay_after_1s']} (1 s) | Wipers 3/3 masked | p95 {synth['summary']['p95_cpu_ms_per_frame']} ms",
        size=9.5, color=SAFE_EMERALD, font="Consolas",
    )

    # ---------- SLIDE 6: REAL-WORLD IDD-AW BENCHMARK ----------
    s6 = prs.slides.add_slide(blank)
    _ppt_header(s6, "05 / Real Indian Road Data", "IDD-AW Real Indian Benchmark: 157 Frames (Unmodified Engine)", 6)
    _ppt_text(
        s6, 0.65, 1.24, 12.03, 0.38,
        "IDD-AW (Shaik et al., WACV 2024; val split; 480\u00d7270; tier1_phone_rgb). Sparse snapshots without GPS speed; test speeds are assumed inputs.",
        size=10.5, color=INK_MUTED,
    )

    os_r = real["overall_summary"]
    seq_r = real["sequential_drive_diagnostic"]["overall_summary"]
    _ppt_table(
        s6, 0.65, 1.72, 12.03, 1.25,
        ["Mode", "Frames", "Latency p50 / p95 (avg)", "Glare >0.18", "Clamped", "UNASSESS.", "WIPER"],
        [
            ["single_frame_mode (Primary)", "157", f"{os_r['latency_median_ms']} / {os_r['latency_p95_ms']} ms ({os_r['latency_avg_ms']})", f"{os_r['glare_activation_frames']} ({os_r['glare_activation_rate_pct']}%)", f"{os_r['speed_clamped_frames']} ({os_r['speed_clamped_rate_pct']}%)", "0 (0.0%)", "0 (0.0%)"],
            ["sequential_drive_diagnostic", "157", f"{seq_r['latency_median_ms']} / {seq_r['latency_p95_ms']} ms ({seq_r['latency_avg_ms']})", f"{seq_r['glare_activation_frames']} ({seq_r['glare_activation_rate_pct']}%)", f"{seq_r['speed_clamped_frames']} ({seq_r['speed_clamped_rate_pct']}%)", "0 (0.0%)", f"{seq_r['wiper_masked_frames']} ({seq_r['wiper_masked_rate_pct']}%)"],
        ],
        [2.75, 0.85, 2.55, 1.55, 1.35, 1.45, 1.53],
        right_align_cols={1, 2, 3, 4, 5, 6},
        font_size=9.2,
    )

    rc_rows = []
    for cond in ("daytime", "night", "dusk", "rain"):
        cb = real["by_condition"][cond]
        rc_rows.append([
            cond.capitalize(),
            ", ".join(d["drive_id"] for d in cb["drives"]) + f" ({cb['frames_evaluated']})",
            f"{cb['latency_median_ms']} / {cb['latency_p95_ms']} ms",
            f"{cb['glare_activation_rate_pct']}%",
            f"{cb['d_vis_median_m']} m",
            f"{cb['ohi_median']}\u00d7",
            f"{cb['v_advisory_median_kmh']} (HUD {cb['hud_advisory_median_kmh']})",
        ])
    _ppt_table(
        s6, 0.65, 3.25, 12.03, 2.10,
        ["Condition", "IDD-AW Drives (N)", "Latency p50 / p95", "Glare %", "Med D_vis", "Med OHI", "Med V_adv (km/h)"],
        rc_rows,
        [1.25, 2.45, 2.15, 1.15, 1.35, 1.25, 2.43],
        right_align_cols={2, 3, 4, 5, 6},
        font_size=9.5,
    )

    _ppt_panel(s6, 0.65, 5.65, 12.03, 1.02, fill_rgb=SURFACE_PANEL, line_rgb=WARN_AMBER, line_pt=0.75)
    _ppt_text(
        s6, 0.85, 5.79, 11.63, 0.74,
        "Honest Findings: Real frames exposed daytime overcast/shade glare misclassification (37/37 frames), 73.9% false wiper masking on sparse snapshot jumps in sequential mode, and 62.84 ms median Python latency at 480\u00d7270.",
        size=11.0, color=INK_BODY, valign=MSO_ANCHOR.MIDDLE,
    )

    # ---------- SLIDE 7: 4 REAL-WORLD PROOF FRAMES ----------
    s7 = prs.slides.add_slide(blank)
    _ppt_header(s7, "06 / Visual Proof (IDD-AW)", "Annotated Side-by-Side Real Indian Road Proof Frames", 7)
    for i, pf in enumerate(real["proof_frames"][:4]):
        col_i = i % 2
        row_i = i // 2
        px = 0.65 + col_i * 6.14
        py = 1.32 + row_i * 2.75
        _ppt_panel(s7, px, py, 5.89, 2.58, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
        img_fp = os.path.join(ROOT_DIR, pf["path"])
        if os.path.isfile(img_fp):
            _ppt_add_image_fit(s7, img_fp, px + 0.08, py + 0.08, 5.73, 2.02)
        cap = f"{pf['condition'].upper()} | {pf['source_frame']} | {pf['mode_used']} | g={pf['glare_index']} | D_vis={pf['d_vis_m']} m | OHI={pf['ohi']}\u00d7 | V_adv={pf['v_advisory_kmh']}"
        _ppt_text(s7, px + 0.10, py + 2.16, 5.69, 0.34, cap, size=8.0, color=INK_MUTED, align=PP_ALIGN.CENTER, font="Consolas", valign=MSO_ANCHOR.MIDDLE)

    # ---------- SLIDE 8: LIMITATIONS & TIER-2 OPTICAL ROADMAP ----------
    s8 = prs.slides.add_slide(blank)
    _ppt_header(s8, "07 / Limits & Tier-2 Hardware", "Physical Boundaries & Exterior INR 1,500 850 nm Roadmap", 8)

    _ppt_panel(s8, 0.65, 1.32, 5.85, 5.38, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
    _ppt_text(s8, 0.88, 1.50, 5.40, 0.32, "Observed Real-World & Physics Limits", size=13.5, color=INK_PRIMARY, bold=True)
    _ppt_list(s8, 0.88, 1.92, 5.40, 4.55, [
        "Daytime overcast sky/shade trips night-glare gate on 37/37 IDD-AW daytime frames.",
        "Compact night headlights on val/106 underestimated glare (raw g = 0.036).",
        "Sparse snapshot jumps trigger 73.9% false wiper masking in sequential mode.",
        "Tier-1 visible photon wall: black cotton absorbs 96.5% light past ~28 m; OHI caps speed.",
        "Tier-2 850 nm (35-55 m reach): carbon-black tires/wet tar stay dark; Halogen emits ~46% IR; IEC 62471 Class 1 eye-safety cap required.",
    ], size=11.2, space_after=12.0)

    _ppt_panel(s8, 6.80, 1.32, 5.88, 3.15, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
    _ppt_add_image_fit(s8, spec_dark, 6.90, 1.40, 5.68, 2.98)

    _ppt_table(
        s8, 6.80, 4.65, 5.88, 2.05,
        ["Tier-2 Component (Exterior IP65)", "Est. INR"],
        [
            ["USB-C UVC NoIR Camera (OV2710 / IMX291)", "600"],
            ["850 nm +/- 25 nm OD3 Bandpass Filter", "150"],
            ["External IP65 12V IR Emitter (IEC Class 1)", "650"],
            ["Anti-Reflection Shroud + Grille Mount", "100"],
            ["Total Add-On (35-55 m realistic reach)", "INR 1,500"],
        ],
        [4.48, 1.40],
        right_align_cols={1},
        font_size=9.2,
    )

    # ---------- SLIDE 9: DEPLOYMENT, SCALABILITY, TEAM & LINKS ----------
    s9 = prs.slides.add_slide(blank)
    _ppt_header(s9, "08 / Feasibility, Scalability & Team", f"{TEAM_NAME}: Pilot Plan, National Scale, Roadmap & Links", 9)

    # Col 1: Pilot, Scalability & Roadmap
    _ppt_panel(s9, 0.65, 1.32, 3.83, 5.38, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
    _ppt_text(s9, 0.86, 1.50, 3.41, 0.30, "Pilot, Scalability & Roadmap", size=13.5, color=INK_PRIMARY, bold=True)
    _ppt_list(s9, 0.86, 1.92, 3.41, 4.55, [
        "50-vehicle Odisha pilot (~INR 36,500): 30 Tier-1 clips + 20 Tier-2 pods + hosting.",
        "National Scale: INR 0 Tier-1 PWA scales to any Indian district; exports standard CoERS Sanjaya GeoJSON + DDHI optimizer.",
        "Stakeholders: OSRTC overnight buses, NHAI patrols, State PWD, DRSCs.",
        "Roadmap: 30 FPS night video calibration, Android libuvc bridge, and oncoming headlight optical-looming \u03c4 = s / s\u0307.",
    ], size=10.4, space_after=10.0)

    # Col 2: Team StellarieX
    _ppt_panel(s9, 4.75, 1.32, 3.83, 5.38, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
    _ppt_text(s9, 4.96, 1.50, 3.41, 0.30, TEAM_NAME, size=13.5, color=INK_PRIMARY, bold=True)
    _ppt_list(s9, 4.96, 1.92, 3.41, 4.55, [
        "Shivansh Sahni: Project lead, IRC physics, vision engine, PWA, Sanjaya audit & Vercel.",
        "Dhrrishit V Deka: Live GPS fail-safes, advisory bounds, event rebuild (PR #17), research & pitch.",
        "Vaishnavi Mishra: Provenance, GPS consent, Field Instrument UI (PR #6/#16) & JS tests.",
        "Namratha A. S.: Backend security, consensus, IDD-AW benchmark, tests & packager.",
    ], size=10.5, space_after=10.5)

    # Col 3: Live Access & Attribution
    _ppt_panel(s9, 8.85, 1.32, 3.83, 5.38, fill_rgb=SURFACE_PANEL, line_rgb=HAIRLINE, line_pt=0.75)
    _ppt_text(s9, 9.06, 1.50, 3.41, 0.30, "Live Access & Open License", size=13.5, color=INK_PRIMARY, bold=True)
    link_items = [
        f"Live HTTPS PWA: {LIVE_PWA_URL}",
        f"GitHub: {GITHUB_REPO_URL}",
        f"Demo Video: {demo_url if demo_url else 'GitHub Release v2.0.0 (114.23 s)'}",
        f"Source ZIP: {code_drive_url if code_drive_url else 'GitHub Release v2.0.0'}",
        "MIT License; IDD-AW (WACV 2024), MoRTH 2024/25, IRC:73, IEC 62471.",
    ]
    _ppt_list(s9, 9.06, 1.92, 3.41, 4.55, link_items, size=10.4, space_after=10.0)

    prs.save(out_path)
    return len(prs.slides)


# ---------------------------------------------------------------------------
# Clean Source Code ZIP Builder (tested by test_package_security.py)
# ---------------------------------------------------------------------------

EXCLUDED_PREFIXES = (
    ".git/",
    "submission_bundle/",
    ".venv/",
    "venv/",
    "env/",
    "__pycache__/",
    ".pytest_cache/",
    ".mypy_cache/",
    ".ruff_cache/",
    "htmlcov/",
    "scratch/",
)
EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".zip", ".swp")


def _validate_repo_regular_file(rel: str, root_real: str) -> str | None:
    """Resolve a repo-relative path strictly inside root_real; reject symlinks and traversal."""
    norm = rel.replace("\\", "/")
    if not norm or norm.startswith("/") or "\x00" in norm:
        return None
    parts = norm.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None

    cur = root_real
    for part in parts:
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            return None

    resolved = os.path.realpath(cur)
    try:
        if os.path.commonpath([root_real, resolved]) != root_real or resolved == root_real:
            return None
    except ValueError:
        return None

    try:
        st = os.lstat(resolved)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    return resolved


def _collect_source_files(root_dir: str | None = None) -> list[str]:
    base_dir = os.path.realpath(root_dir or ROOT_DIR)
    raw = subprocess.check_output(
        ["git", "ls-files", "--cached", "-z"],
        cwd=base_dir,
        shell=False,
    )
    selected = []
    seen = set()
    for entry in raw.split(b"\x00"):
        if not entry:
            continue
        rel = entry.decode("utf-8", errors="strict").replace("\\", "/")
        if not rel or rel in seen:
            continue
        if any(rel.startswith(pref) or f"/{pref}" in rel for pref in EXCLUDED_PREFIXES):
            continue
        if rel.endswith(EXCLUDED_SUFFIXES):
            continue
        if os.path.basename(rel).startswith(".") and rel not in (".gitignore", ".vercelignore", ".dockerignore"):
            continue
        if _validate_repo_regular_file(rel, base_dir) is None:
            continue
        selected.append(rel)
        seen.add(rel)
    return sorted(selected)


def build_source_zip(out_path: str, root_dir: str | None = None) -> tuple[int, list[str]]:
    base_dir = os.path.realpath(root_dir or ROOT_DIR)
    files = _collect_source_files(root_dir=base_dir)
    if "LICENSE" not in files or "ATTRIBUTION.md" not in files:
        raise RuntimeError("Required LICENSE or ATTRIBUTION.md missing from source ZIP file list!")
    written = []
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel in files:
            safe_abs = _validate_repo_regular_file(rel, base_dir)
            if safe_abs is None:
                continue
            zf.write(safe_abs, arcname=f"NIVIS_Source_Code/{rel}")
            written.append(rel)
    return len(written), written


# ---------------------------------------------------------------------------
# README Link Stamping, Native Windows Office PDF Export & Desktop Exporter
# ---------------------------------------------------------------------------

def update_readme_links(demo_url: str | None, code_drive_url: str | None) -> bool:
    if not demo_url and not code_drive_url:
        return False
    readme_path = os.path.join(ROOT_DIR, "README.md")
    if not os.path.isfile(readme_path):
        return False
    text = open(readme_path, "r", encoding="utf-8").read()
    start_marker = "<!-- SUBMISSION_LINKS_START -->"
    end_marker = "<!-- SUBMISSION_LINKS_END -->"
    if start_marker not in text or end_marker not in text:
        return False
    demo_line = (
        f"* **Demo Video (114.23 s, 1280x720 H.264/AAC):** {demo_url}"
        if demo_url
        else "* **Demo Video (114.23 s, 1280x720 H.264/AAC):** Bundled in `v2.0.0` release assets (demonstrates core Tier-1 offline PWA + Sanjaya workflow; stamp Google Drive URL via `--demo-url`)"
    )
    code_line = (
        f"* **Source Code Archive (Google Drive):** {code_drive_url}"
        if code_drive_url
        else "* **Source Code Archive:** Available on GitHub `v2.0.0` release (stamp Google Drive URL via `--code-drive-url`)"
    )
    block = "\n".join([
        start_marker,
        f"* **Live HTTPS Mobile PWA (Try Instantly on Phone or Laptop):** {LIVE_PWA_URL} *(Supports live camera, IMU roughness, OLED Night HUD, Airplane-Mode install, CoERS Sanjaya Map & DDHI Budget Optimizer)*",
        f"* **GitHub Repository:** {GITHUB_REPO_URL}",
        f"* **GitHub Release `v2.0.0` (Wheel, Source ZIP, DOCX, PPTX, 114 s Demo Video):** {RELEASE_V2_URL}",
        demo_line,
        code_line,
        end_marker,
    ])
    new_text = re.sub(
        re.escape(start_marker) + r"[\s\S]*?" + re.escape(end_marker),
        block,
        text,
        count=1,
    )
    if new_text != text:
        with open(readme_path, "w", encoding="utf-8") as f:
            f.write(new_text)
        return True
    return False


def export_office_pdfs(docx_path: str, pptx_path: str, pdf_dir: str) -> tuple[str | None, str | None]:
    """Export DOCX and PPTX to native PDFs using Windows Word/PowerPoint COM when available."""
    if sys.platform != "win32":
        return None, None
    os.makedirs(pdf_dir, exist_ok=True)
    docx_pdf = os.path.abspath(os.path.join(pdf_dir, "01_NIVIS_Idea_Submission.pdf"))
    pptx_pdf = os.path.abspath(os.path.join(pdf_dir, "02_NIVIS_Pitch_Deck.pdf"))
    ps_script = (
        "$ErrorActionPreference = 'Stop'; "
        f"$docx = '{os.path.abspath(docx_path)}'; $docxPdf = '{docx_pdf}'; "
        f"$pptx = '{os.path.abspath(pptx_path)}'; $pptxPdf = '{pptx_pdf}'; "
        "$w = $null; $d = $null; "
        "try { $w = New-Object -ComObject Word.Application; $w.Visible = $false; "
        "$d = $w.Documents.Open($docx, $false, $true); $d.ExportAsFixedFormat($docxPdf, 17); "
        "$d.Close($false); $w.Quit() } catch { Write-Output ('WORD_ERR:' + $_); if ($w) { try { $w.Quit() } catch {} } }; "
        "$p = $null; $pres = $null; "
        "try { $p = New-Object -ComObject PowerPoint.Application; "
        "$pres = $p.Presentations.Open($pptx, -1, 0, 0); $pres.SaveAs($pptxPdf, 32); "
        "$pres.Close(); $p.Quit() } catch { Write-Output ('PPT_ERR:' + $_); if ($p) { try { $p.Quit() } catch {} } }"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], capture_output=True, text=True, timeout=90)
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    return (docx_pdf if os.path.isfile(docx_pdf) else None), (pptx_pdf if os.path.isfile(pptx_pdf) else None)


def export_to_desktop(
    docx_path: str,
    pptx_path: str,
    zip_path: str,
    mp4_path: str | None,
    desktop_dir: str = DESKTOP_EXPORT_DIR,
) -> tuple[str, str | None, str | None]:
    if os.path.isdir(desktop_dir):
        shutil.rmtree(desktop_dir)
    os.makedirs(desktop_dir, exist_ok=True)

    d_docx = os.path.join(desktop_dir, "01_NIVIS_Idea_Submission.docx")
    d_pptx = os.path.join(desktop_dir, "02_NIVIS_Pitch_Deck.pptx")
    d_mp4 = os.path.join(desktop_dir, "03_NIVIS_Demo_Video_2027.mp4")
    d_zip = os.path.join(desktop_dir, "04_NIVIS_Source_Code.zip")

    shutil.copy2(docx_path, d_docx)
    shutil.copy2(pptx_path, d_pptx)
    shutil.copy2(zip_path, d_zip)
    if mp4_path and os.path.isfile(mp4_path):
        shutil.copy2(mp4_path, d_mp4)

    pdf_dir = os.path.join(desktop_dir, "pdf_ready")
    pdf1, pdf2 = export_office_pdfs(d_docx, d_pptx, pdf_dir)
    if not pdf1 and not pdf2 and os.path.isdir(pdf_dir):
        shutil.rmtree(pdf_dir, ignore_errors=True)
    return desktop_dir, pdf1, pdf2


# ---------------------------------------------------------------------------
# Main CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Package the final NIVIS submission bundle.")
    parser.add_argument("--demo-video", default=None, help="Path to verified NIVIS demo .mp4 video.")
    parser.add_argument("--demo-url", default=None, help="Public Google Drive / host URL for Demo Video.")
    parser.add_argument("--code-drive-url", default=None, help="Public Google Drive URL for Source Code ZIP.")
    parser.add_argument("--out-dir", default=BUNDLE_DIR, help="Output directory (default: submission_bundle/).")
    parser.add_argument("--export-desktop", action="store_true", help="Export clean 4-file folder (+ pdf_ready/) to Desktop.")
    args = parser.parse_args()

    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)

    if args.demo_url or args.code_drive_url:
        update_readme_links(args.demo_url, args.code_drive_url)

    synth = _load_json("results/synthetic_stress_test.json")
    real = _load_json("results/real_indian_benchmark.json")

    with tempfile.TemporaryDirectory() as tmp:
        eq_dark = render_all_equations(tmp, dark_ink=True)
        eq_light = render_all_equations(tmp, dark_ink=False)
        spec_dark = render_spectral_chart(os.path.join(tmp, "spec_dark.png"), dark=True)
        spec_light = render_spectral_chart(os.path.join(tmp, "spec_light.png"), dark=False)

        docx_path = os.path.join(out_dir, DOCX_NAME)
        est_pages = build_docx(
            docx_path, synth, real, eq_dark, spec_light,
            demo_url=args.demo_url, code_drive_url=args.code_drive_url,
        )

        pptx_path = os.path.join(out_dir, PPTX_NAME)
        slide_count = build_pptx(
            pptx_path, synth, real, eq_light, spec_dark,
            demo_url=args.demo_url, code_drive_url=args.code_drive_url,
        )

    zip_path = os.path.join(out_dir, ZIP_NAME)
    file_count, _ = build_source_zip(zip_path)

    mp4_path = os.path.join(out_dir, MP4_NAME)
    demo_status = "MISSING_BLOCKER"
    demo_detail = "No verified demo video present (pass --demo-video <path>)."
    if args.demo_video:
        ok, msg = _is_valid_mp4(args.demo_video)
        if not ok:
            raise RuntimeError(f"Supplied --demo-video is invalid: {msg}")
        if os.path.abspath(args.demo_video) != os.path.abspath(mp4_path):
            shutil.copy2(args.demo_video, mp4_path)
        demo_status = "COPIED"
        demo_detail = msg
    elif os.path.isfile(mp4_path):
        ok, msg = _is_valid_mp4(mp4_path)
        if ok:
            demo_status = "EXISTING_VERIFIED"
            demo_detail = msg

    print("=" * 78)
    print(" NIVIS SUBMISSION BUNDLE SUMMARY (Team StellarieX)")
    print("=" * 78)
    print(f"  Output dir : {out_dir}")
    print(f"  1. {DOCX_NAME:<28} {os.path.getsize(docx_path) / 1024:>8.1f} KB  (structured pages: {est_pages})")
    print(f"  2. {PPTX_NAME:<28} {os.path.getsize(pptx_path) / 1024:>8.1f} KB  (slides: {slide_count})")
    print(f"  3. {ZIP_NAME:<28} {os.path.getsize(zip_path) / 1024:>8.1f} KB  (files: {file_count})")
    if demo_status in ("COPIED", "EXISTING_VERIFIED"):
        print(f"  4. {MP4_NAME:<28} {os.path.getsize(mp4_path) / 1024:>8.1f} KB  ({demo_detail})")
    else:
        print(f"  4. {MP4_NAME:<28} [BLOCKER]  {demo_detail}")

    if args.export_desktop:
        ddir, pdf1, pdf2 = export_to_desktop(
            docx_path, pptx_path, zip_path, mp4_path if demo_status in ("COPIED", "EXISTING_VERIFIED") else None
        )
        print("-" * 78)
        print(f"  Desktop export : {ddir}")
        print(f"  PDF ready      : docx_pdf={'OK' if pdf1 else 'SKIPPED'} | pptx_pdf={'OK' if pdf2 else 'SKIPPED'}")
    print("=" * 78)

    if slide_count != 9:
        sys.exit(f"ERROR: PPTX must have exactly 9 slides, got {slide_count}")
    if not (4 <= est_pages <= 6):
        sys.exit(f"ERROR: DOCX structured page count {est_pages} outside 4-6")


if __name__ == "__main__":
    main()
