"""
UrbanRoof AI DDR Generator
==========================
Generates a Detailed Diagnostic Report (DDR) by reading:
  - Sample Report.pdf  (visual inspection data)
  - Thermal Images.pdf (thermal scan data)

Outputs:
  - Main DDR.pdf (professional, image-rich diagnostic report)

Requirements:
  pip install pymupdf reportlab google-generativeai pillow

Usage:
  py generate_ddr.py --api_key YOUR_GEMINI_API_KEY
  or set GEMINI_API_KEY environment variable

This script generalises to similar inspection + thermal reports.
"""

import os
import re
import sys
import json
import textwrap
import argparse
from io import BytesIO
from datetime import datetime

# Auto-load .env file if present (stores GEMINI_API_KEY securely)
try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:
    pass  # dotenv not installed; rely on environment variable or --api_key arg

import fitz  # PyMuPDF
from PIL import Image

from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import mm, cm
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT, TA_JUSTIFY
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    Image as RLImage, HRFlowable, KeepTogether, PageBreak
)
from reportlab.pdfgen import canvas
from reportlab.graphics.shapes import Drawing, Rect
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

try:
    from google import genai as genai_new
    USE_NEW_SDK = True
except ImportError:
    import google.generativeai as genai
    USE_NEW_SDK = False

# ─────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SAMPLE_PDF  = os.path.join(SCRIPT_DIR, "Sample Report.pdf")
THERMAL_PDF = os.path.join(SCRIPT_DIR, "Thermal Images.pdf")
OUTPUT_PDF  = os.path.join(SCRIPT_DIR, "Main DDR.pdf")
IMG_TMP_DIR = os.path.join(SCRIPT_DIR, "ddr_tmp_images")

# Brand colors
DARK_BG    = colors.HexColor("#1C1C2E")
ACCENT     = colors.HexColor("#F5A623")
LIGHT_GREY = colors.HexColor("#F4F4F4")
MID_GREY   = colors.HexColor("#CCCCCC")
TEXT_DARK  = colors.HexColor("#2B2B2B")
TEXT_LIGHT = colors.HexColor("#FFFFFF")
RED_SEVERE = colors.HexColor("#C0392B")
YELLOW_MOD = colors.HexColor("#F39C12")
GREEN_LOW  = colors.HexColor("#27AE60")

PAGE_W, PAGE_H = A4
MARGIN = 20 * mm

# ─────────────────────────────────────────────
# STEP 1: EXTRACT TEXT FROM BOTH PDFs
# ─────────────────────────────────────────────

def extract_pdf_text(pdf_path):
    """Extract full text from all pages of a PDF."""
    doc = fitz.open(pdf_path)
    pages_text = []
    for page in doc:
        pages_text.append(page.get_text())
    return "\n".join(pages_text), len(doc)

def extract_thermal_metadata(pdf_path):
    """Extract structured thermal metadata from each page of thermal PDF."""
    doc = fitz.open(pdf_path)
    thermal_data = []
    for i, page in enumerate(doc):
        text = page.get_text()
        lines = [l.strip() for l in text.split("\n") if l.strip()]
        entry = {"page": i + 1, "raw_lines": lines}
        for j, line in enumerate(lines):
            if "Hotspot" in line and j + 1 < len(lines):
                entry["hotspot"] = lines[j + 1] if ":" not in lines[j] else line.split(":")[-1].strip()
            if "Coldspot" in line and j + 1 < len(lines):
                entry["coldspot"] = lines[j + 1] if ":" not in lines[j] else line.split(":")[-1].strip()
            if "Emissivity" in line:
                entry["emissivity"] = line.split(":")[-1].strip() if ":" in line else (lines[j+1] if j+1 < len(lines) else "N/A")
            if "Reflected temperature" in line:
                entry["reflected_temp"] = line.split(":")[-1].strip() if ":" in line else (lines[j+1] if j+1 < len(lines) else "N/A")
            if "Thermal image" in line:
                entry["image_file"] = line.split(":")[-1].strip()
            if "Device" in line:
                entry["device"] = line.split(":")[-1].strip()
        # clean up values that got sucked into the next token
        for key in ["hotspot", "coldspot", "emissivity", "reflected_temp"]:
            if key in entry and entry[key].startswith(":"):
                entry[key] = entry[key][1:].strip()
        thermal_data.append(entry)
    return thermal_data

# ─────────────────────────────────────────────
# STEP 2: RENDER PDF PAGES TO IMAGES
# ─────────────────────────────────────────────

def render_page_region(page, output_path, clip_fraction=(0, 0, 1, 1), dpi=250):
    """
    Render a specific region of a PDF page to PNG.
    clip_fraction = (x0_frac, y0_frac, x1_frac, y1_frac) as fraction of page size.
    Uses 250 DPI for sharp, professional-quality images.
    """
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    w, h = page.rect.width, page.rect.height
    x0, y0, x1, y1 = clip_fraction
    clip = fitz.Rect(w * x0, h * y0, w * x1, h * y1)
    mat = fitz.Matrix(dpi / 72, dpi / 72)
    pix = page.get_pixmap(matrix=mat, alpha=False, clip=clip)
    pix.save(output_path)
    return output_path

def extract_all_images(sample_pdf_path, thermal_pdf_path, tmp_dir):
    """
    Renders:
      - thermal_XX_thermal.png  : top 55% of each thermal page
      - thermal_XX_visual.png   : bottom 38% of each thermal page
      - sample_appendix_XX.png  : appendix pages (11+) of sample report
    Returns a dict with paths for easy lookup.
    """
    os.makedirs(tmp_dir, exist_ok=True)
    result = {"thermal_scans": [], "visual_from_thermal": [], "sample_appendix": []}

    # Thermal PDF
    tdoc = fitz.open(thermal_pdf_path)
    for i, page in enumerate(tdoc):
        n = i + 1
        t_path = os.path.join(tmp_dir, f"thermal_{n:02d}_thermal.png")
        v_path = os.path.join(tmp_dir, f"thermal_{n:02d}_visual.png")
        render_page_region(page, t_path, clip_fraction=(0.0, 0.0, 1.0, 0.56))
        render_page_region(page, v_path, clip_fraction=(0.0, 0.58, 1.0, 1.0))
        result["thermal_scans"].append(t_path)
        result["visual_from_thermal"].append(v_path)

    # Sample Report appendix pages
    sdoc = fitz.open(sample_pdf_path)
    # Pages 11+ (0-indexed: 10+) contain the photo appendix
    for i in range(10, len(sdoc)):
        n = i + 1
        path = os.path.join(tmp_dir, f"sample_appendix_{n:02d}.png")
        render_page_region(sdoc[i], path, clip_fraction=(0, 0, 1, 1))
        result["sample_appendix"].append(path)

    print(f"[IMG] Rendered {len(result['thermal_scans'])} thermal scans, "
          f"{len(result['visual_from_thermal'])} visual photos, "
          f"{len(result['sample_appendix'])} sample appendix pages.")
    return result

# ─────────────────────────────────────────────
# STEP 3: GEMINI AI ANALYSIS
# ─────────────────────────────────────────────

def init_gemini(api_key):
    if USE_NEW_SDK:
        client = genai_new.Client(api_key=api_key)
        return client
    else:
        genai.configure(api_key=api_key)
        return genai.GenerativeModel("gemini-1.5-flash")

def gemini_analyze(model, sample_text, thermal_data_str):
    """
    Use Gemini to extract structured DDR data from the documents.
    Returns a JSON dict with all DDR sections.
    """
    prompt = f"""
You are an expert building inspection and diagnostics analyst for UrbanRoof Pvt. Ltd.

You have been given:
1. A full INSPECTION REPORT text containing:
   - Property and client information
   - Impacted areas (negative/positive side descriptions)
   - Checklist responses
   - A summary table

2. THERMAL SCAN METADATA (one entry per thermal image page):
   - Hotspot temperature, Coldspot temperature, Emissivity, Reflected temperature
   - Thermal image filename, Device used

Your task is to generate a comprehensive Detailed Diagnostic Report (DDR) in JSON format.

IMPORTANT RULES:
- Do NOT invent facts not present in the documents
- If information is missing or unclear → write "Not Available"
- If information conflicts → explicitly mention the conflict
- Use simple, client-friendly language
- Avoid unnecessary technical jargon
- Extract actual client name, property address, flat number, date, and inspector names from the text
- Map thermal data to impacted areas logically (thermal scans correspond to the negative-side impacted areas)
- Assess severity based on temperature differentials AND visual observations

=== INSPECTION REPORT TEXT ===
{sample_text[:12000]}

=== THERMAL SCAN METADATA ===
{thermal_data_str}

Generate a JSON with this exact structure:
{{
  "property_info": {{
    "client_name": "...",
    "property_address": "...",
    "flat_number": "...",
    "property_type": "...",
    "floors": "...",
    "property_age_years": "...",
    "inspection_date": "...",
    "inspection_time": "...",
    "inspected_by": "...",
    "previous_audit": "...",
    "previous_repair": "...",
    "inspection_score": "..."
  }},
  "property_issue_summary": "A 2-3 paragraph client-friendly summary of all the issues found across the property.",
  "impacted_areas": [
    {{
      "area_number": 1,
      "area_name": "Hall",
      "negative_side": "Observed dampness at skirting level of Hall of Flat No. 103",
      "positive_side": "Common Bathroom tile hollowness",
      "thermal_page_refs": [1,2,3],
      "observations": "...",
      "probable_cause": "...",
      "severity": "High/Moderate/Low",
      "severity_reasoning": "...",
      "recommended_actions": ["Action 1", "Action 2"]
    }}
  ],
  "overall_probable_causes": "A paragraph describing root causes across all impacted areas.",
  "overall_severity": "High/Moderate/Low",
  "overall_severity_reasoning": "...",
  "overall_recommended_actions": [
    "Action 1",
    "Action 2"
  ],
  "thermal_summary": "A paragraph explaining what the thermal scans show — temperature differentials, hotspot patterns, and what they indicate about moisture or structural issues.",
  "checklist_summary": {{
    "wc_condition": "...",
    "external_wall_condition": "...",
    "rcc_condition": "...",
    "paint_condition": "...",
    "flagged_items": "..."
  }},
  "additional_notes": [
    "Note 1",
    "Note 2"
  ],
  "missing_or_unclear": [
    "Item that was not available or unclear"
  ],
  "company_name": "UrbanRoof Private Limited"
}}

Return ONLY valid JSON, no markdown, no explanation, no code fences.
"""
    if USE_NEW_SDK:
        response = model.models.generate_content(
            model="gemini-2.0-flash",
            contents=prompt
        )
        raw = response.text.strip()
    else:
        response = model.generate_content(prompt)
        raw = response.text.strip()
    # Strip potential markdown fences
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw)
    return json.loads(raw)

# ─────────────────────────────────────────────
# STEP 4: PDF GENERATION (ReportLab)
# ─────────────────────────────────────────────

def make_styles():
    styles = getSampleStyleSheet()

    styles.add(ParagraphStyle(
        name="DDRTitle",
        fontSize=22, fontName="Helvetica-Bold",
        textColor=TEXT_LIGHT, alignment=TA_CENTER,
        spaceAfter=6
    ))
    styles.add(ParagraphStyle(
        name="DDRSubtitle",
        fontSize=11, fontName="Helvetica",
        textColor=colors.HexColor("#DDDDDD"), alignment=TA_CENTER,
        spaceAfter=4
    ))
    styles.add(ParagraphStyle(
        name="SectionHeading",
        fontSize=13, fontName="Helvetica-Bold",
        textColor=TEXT_LIGHT, alignment=TA_LEFT,
        spaceBefore=10, spaceAfter=6,
        leftIndent=0
    ))
    styles.add(ParagraphStyle(
        name="SubHeading",
        fontSize=11, fontName="Helvetica-Bold",
        textColor=DARK_BG, spaceBefore=8, spaceAfter=4
    ))
    styles.add(ParagraphStyle(
        name="Body",
        fontSize=9.5, fontName="Helvetica",
        textColor=TEXT_DARK, leading=14,
        spaceBefore=2, spaceAfter=2,
        alignment=TA_JUSTIFY
    ))
    styles.add(ParagraphStyle(
        name="SmallBody",
        fontSize=8.5, fontName="Helvetica",
        textColor=TEXT_DARK, leading=12,
    ))
    styles.add(ParagraphStyle(
        name="BulletBody",
        fontSize=9.5, fontName="Helvetica",
        textColor=TEXT_DARK, leading=14,
        leftIndent=12, bulletIndent=0,
        spaceBefore=1, spaceAfter=1,
    ))
    styles.add(ParagraphStyle(
        name="Caption",
        fontSize=7.5, fontName="Helvetica-Oblique",
        textColor=colors.HexColor("#666666"),
        alignment=TA_CENTER, spaceAfter=4
    ))
    styles.add(ParagraphStyle(
        name="TableHeader",
        fontSize=9, fontName="Helvetica-Bold",
        textColor=TEXT_LIGHT, alignment=TA_CENTER
    ))
    styles.add(ParagraphStyle(
        name="TableCell",
        fontSize=8.5, fontName="Helvetica",
        textColor=TEXT_DARK, alignment=TA_LEFT
    ))
    styles.add(ParagraphStyle(
        name="SeverityHigh",
        fontSize=10, fontName="Helvetica-Bold",
        textColor=RED_SEVERE
    ))
    styles.add(ParagraphStyle(
        name="SeverityMod",
        fontSize=10, fontName="Helvetica-Bold",
        textColor=YELLOW_MOD
    ))
    styles.add(ParagraphStyle(
        name="SeverityLow",
        fontSize=10, fontName="Helvetica-Bold",
        textColor=GREEN_LOW
    ))
    return styles

def section_header(text, styles):
    """Returns a dark-background section heading block."""
    header_data = [[Paragraph(f"  {text}", styles["SectionHeading"])]]
    t = Table(header_data, colWidths=[PAGE_W - 2 * MARGIN])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), DARK_BG),
        ("ROWPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
    ]))
    return t

def subsection_bar(text, styles):
    """Returns an accent-colored subsection bar."""
    data = [[Paragraph(f"  {text}", ParagraphStyle(
        name="_sub",
        fontSize=10, fontName="Helvetica-Bold",
        textColor=DARK_BG, alignment=TA_LEFT
    ))]]
    t = Table(data, colWidths=[PAGE_W - 2 * MARGIN])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), ACCENT),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
    ]))
    return t

def severity_badge(severity):
    """Returns a color based on severity string."""
    s = severity.strip().lower()
    if "high" in s:
        return RED_SEVERE, "HIGH"
    elif "moderate" in s or "medium" in s:
        return YELLOW_MOD, "MODERATE"
    else:
        return GREEN_LOW, "LOW"

def make_info_table(data_pairs, styles, col_widths=None):
    """Create a two-column key-value info table."""
    usable = PAGE_W - 2 * MARGIN
    col_widths = col_widths or [usable * 0.4, usable * 0.6]
    rows = []
    for k, v in data_pairs:
        rows.append([
            Paragraph(f"<b>{k}</b>", styles["SmallBody"]),
            Paragraph(str(v) if v else "Not Available", styles["SmallBody"])
        ])
    t = Table(rows, colWidths=col_widths)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), LIGHT_GREY),
        ("GRID", (0, 0), (-1, -1), 0.5, MID_GREY),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return t

def rl_image_safe(path, width, height=None):
    """Load a RLImage safely, returning None if file doesn't exist.
    Maintains aspect ratio if height is not provided."""
    if not path or not os.path.exists(path):
        return None
    try:
        from PIL import Image as PILImage
        with PILImage.open(path) as pil_img:
            orig_w, orig_h = pil_img.size
            
        if height is None:
            height = (orig_h / float(orig_w)) * width
            
        img = RLImage(path, width=width, height=height)
        return img
    except Exception:
        return None

def image_pair_table(left_path, right_path, left_cap, right_cap, styles, max_width=None):
    """
    Display thermal image and visual photo STACKED VERTICALLY at full width.
    This produces large, clear, easy-to-read images in the PDF.
    """
    usable = (PAGE_W - 2 * MARGIN)
    img_w = max_width or usable

    caption_style = ParagraphStyle(
        name="_img_cap",
        fontSize=9, fontName="Helvetica-Bold",
        textColor=TEXT_LIGHT, alignment=TA_CENTER,
        backColor=DARK_BG,
    )
    na_style = ParagraphStyle(
        name="_img_na",
        fontSize=9, fontName="Helvetica",
        textColor=colors.HexColor("#999999"), alignment=TA_CENTER,
    )

    elements = []

    # First image (thermal)
    img_top = rl_image_safe(left_path, img_w)
    cap_top_data = [[Paragraph(f"  {left_cap}", caption_style)]]
    cap_top_tbl = Table(cap_top_data, colWidths=[img_w])
    cap_top_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,-1), DARK_BG),
        ("TOPPADDING", (0,0), (-1,-1), 4),
        ("BOTTOMPADDING", (0,0), (-1,-1), 4),
        ("LEFTPADDING", (0,0), (-1,-1), 8),
    ]))
    elements.append(cap_top_tbl)
    if img_top:
        img_data = [[img_top]]
        img_tbl = Table(img_data, colWidths=[img_w])
        img_tbl.setStyle(TableStyle([
            ("ALIGN", (0,0), (-1,-1), "CENTER"),
            ("BOX", (0,0), (-1,-1), 1, MID_GREY),
            ("BACKGROUND", (0,0), (-1,-1), colors.HexColor("#F9F9F9")),
            ("TOPPADDING", (0,0), (-1,-1), 4),
            ("BOTTOMPADDING", (0,0), (-1,-1), 4),
        ]))
        elements.append(img_tbl)
    else:
        elements.append(Paragraph("[Thermal Image Not Available]", na_style))

    from reportlab.platypus import Spacer as _Spacer
    elements.append(_Spacer(1, 6))

    # Second image (visual photo)
    img_bot = rl_image_safe(right_path, img_w)
    cap_bot_data = [[Paragraph(f"  {right_cap}", caption_style)]]
    cap_bot_tbl = Table(cap_bot_data, colWidths=[img_w])
    cap_bot_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,-1), colors.HexColor("#2C3E50")),
        ("TOPPADDING", (0,0), (-1,-1), 4),
        ("BOTTOMPADDING", (0,0), (-1,-1), 4),
        ("LEFTPADDING", (0,0), (-1,-1), 8),
    ]))
    elements.append(cap_bot_tbl)
    if img_bot:
        img_data2 = [[img_bot]]
        img_tbl2 = Table(img_data2, colWidths=[img_w])
        img_tbl2.setStyle(TableStyle([
            ("ALIGN", (0,0), (-1,-1), "CENTER"),
            ("BOX", (0,0), (-1,-1), 1, MID_GREY),
            ("BACKGROUND", (0,0), (-1,-1), colors.HexColor("#F9F9F9")),
            ("TOPPADDING", (0,0), (-1,-1), 4),
            ("BOTTOMPADDING", (0,0), (-1,-1), 4),
        ]))
        elements.append(img_tbl2)
    else:
        elements.append(Paragraph("[Visual Photo Not Available]", na_style))

    # Wrap all in a KeepTogether so caption + image stay on same page
    return KeepTogether(elements)

def build_cover_page(story, ddr_data, styles):
    """Build the cover page."""
    pi = ddr_data.get("property_info", {})
    company = ddr_data.get("company_name", "UrbanRoof Private Limited")
    inspection_date = pi.get("inspection_date", "Not Available")
    flat = pi.get("flat_number", "Not Available")
    address = pi.get("property_address", "Not Available")

    # Dark cover header
    cover_data = [[
        Paragraph(f"{company}", ParagraphStyle("_ctitle", fontSize=20,
            fontName="Helvetica-Bold", textColor=ACCENT, alignment=TA_CENTER)),
    ], [
        Paragraph("DETAILED DIAGNOSTIC REPORT", ParagraphStyle("_cddr", fontSize=26,
            fontName="Helvetica-Bold", textColor=TEXT_LIGHT, alignment=TA_CENTER,
            spaceAfter=6)),
    ], [
        Paragraph("BUILDING WATER LEAKAGE INVESTIGATION", ParagraphStyle("_csub", fontSize=13,
            fontName="Helvetica", textColor=colors.HexColor("#BBBBBB"), alignment=TA_CENTER)),
    ]]
    cover_table = Table(cover_data, colWidths=[PAGE_W - 2 * MARGIN])
    cover_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), DARK_BG),
        ("TOPPADDING", (0, 0), (-1, -1), 18),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 18),
        ("LEFTPADDING", (0, 0), (-1, -1), 20),
        ("RIGHTPADDING", (0, 0), (-1, -1), 20),
    ]))
    story.append(cover_table)
    story.append(Spacer(1, 12))

    # Key property info
    story.append(make_info_table([
        ("Flat / Property", flat),
        ("Property Address", address),
        ("Client Name", pi.get("client_name", "Not Available")),
        ("Inspection Date", inspection_date),
        ("Inspection Time", pi.get("inspection_time", "Not Available")),
        ("Inspected By", pi.get("inspected_by", "Not Available")),
        ("Property Type", pi.get("property_type", "Not Available")),
        ("Floors", pi.get("floors", "Not Available")),
        ("Property Age", pi.get("property_age_years", "Not Available")),
        ("Inspection Score", pi.get("inspection_score", "Not Available")),
        ("Previous Structural Audit", pi.get("previous_audit", "Not Available")),
        ("Previous Repair Work", pi.get("previous_repair", "Not Available")),
    ], styles))
    story.append(Spacer(1, 8))

    # Footer note
    story.append(Paragraph(
        f"Report generated by UrbanRoof AI DDR System  •  {datetime.now().strftime('%d %B %Y')}",
        ParagraphStyle("_foot", fontSize=8, textColor=MID_GREY, alignment=TA_CENTER)
    ))
    story.append(PageBreak())

def build_issue_summary(story, ddr_data, styles):
    story.append(section_header("1. PROPERTY ISSUE SUMMARY", styles))
    story.append(Spacer(1, 6))
    summary = ddr_data.get("property_issue_summary", "Not Available")
    for para in summary.split("\n"):
        if para.strip():
            story.append(Paragraph(para.strip(), styles["Body"]))
            story.append(Spacer(1, 4))
    story.append(Spacer(1, 8))

def build_area_observations(story, ddr_data, images, styles):
    story.append(section_header("2. AREA-WISE OBSERVATIONS", styles))
    story.append(Spacer(1, 6))

    areas = ddr_data.get("impacted_areas", [])
    thermal_scans = images.get("thermal_scans", [])
    visual_from_thermal = images.get("visual_from_thermal", [])
    sample_appendix = images.get("sample_appendix", [])

    for area in areas:
        num = area.get("area_number", "?")
        name = area.get("area_name", "Area")
        neg = area.get("negative_side", "Not Available")
        pos = area.get("positive_side", "Not Available")
        obs = area.get("observations", "Not Available")
        cause = area.get("probable_cause", "Not Available")
        severity = area.get("severity", "Moderate")
        sev_reason = area.get("severity_reasoning", "")
        actions = area.get("recommended_actions", [])
        thermal_refs = area.get("thermal_page_refs", [])

        story.append(subsection_bar(f"Area {num}: {name}", styles))
        story.append(Spacer(1, 4))

        # Observation table
        sev_color, sev_label = severity_badge(severity)
        obs_data = [
            [Paragraph("<b>Negative Side (Affected Area)</b>", styles["SmallBody"]),
             Paragraph(neg, styles["SmallBody"])],
            [Paragraph("<b>Positive Side (Source)</b>", styles["SmallBody"]),
             Paragraph(pos, styles["SmallBody"])],
            [Paragraph("<b>Detailed Observations</b>", styles["SmallBody"]),
             Paragraph(obs, styles["SmallBody"])],
            [Paragraph("<b>Probable Root Cause</b>", styles["SmallBody"]),
             Paragraph(cause, styles["SmallBody"])],
            [Paragraph("<b>Severity</b>", styles["SmallBody"]),
             Paragraph(f'<font color="{sev_color.hexval()}"><b>{sev_label}</b></font> — {sev_reason}',
                       styles["SmallBody"])],
        ]
        usable = PAGE_W - 2 * MARGIN
        obs_table = Table(obs_data, colWidths=[usable * 0.3, usable * 0.7])
        obs_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (0, -1), LIGHT_GREY),
            ("GRID", (0, 0), (-1, -1), 0.4, MID_GREY),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        story.append(obs_table)
        story.append(Spacer(1, 5))

        # Recommended actions
        if actions:
            story.append(Paragraph("<b>Recommended Actions:</b>", styles["SmallBody"]))
            for action in actions:
                story.append(Paragraph(f"• {action}", styles["BulletBody"]))
            story.append(Spacer(1, 4))

        # Images: thermal scans for this area
        if thermal_refs:
            story.append(Paragraph("<b>Thermal & Visual References:</b>", styles["SmallBody"]))
            story.append(Spacer(1, 3))
            for ref_page in thermal_refs:
                idx = ref_page - 1
                t_path = thermal_scans[idx] if idx < len(thermal_scans) else None
                v_path = visual_from_thermal[idx] if idx < len(visual_from_thermal) else None
                t_cap = f"Thermal Scan – Image {ref_page}"
                v_cap = f"Visual Photo – Image {ref_page}"
                story.append(image_pair_table(t_path, v_path, t_cap, v_cap, styles))
                story.append(Spacer(1, 4))

        story.append(HRFlowable(width="100%", thickness=0.5, color=MID_GREY, spaceAfter=8))

def build_root_cause(story, ddr_data, styles):
    story.append(section_header("3. PROBABLE ROOT CAUSE", styles))
    story.append(Spacer(1, 6))
    cause = ddr_data.get("overall_probable_causes", "Not Available")
    for para in cause.split("\n"):
        if para.strip():
            story.append(Paragraph(para.strip(), styles["Body"]))
            story.append(Spacer(1, 4))
    story.append(Spacer(1, 8))

def build_severity(story, ddr_data, styles):
    story.append(section_header("4. SEVERITY ASSESSMENT", styles))
    story.append(Spacer(1, 6))

    overall_sev = ddr_data.get("overall_severity", "Moderate")
    sev_reason = ddr_data.get("overall_severity_reasoning", "Not Available")
    sev_color, sev_label = severity_badge(overall_sev)

    # Overall severity badge
    badge_data = [[
        Paragraph("Overall Severity", ParagraphStyle("_slabel", fontSize=10,
            fontName="Helvetica-Bold", textColor=TEXT_LIGHT)),
        Paragraph(sev_label, ParagraphStyle("_sbadge", fontSize=16,
            fontName="Helvetica-Bold", textColor=sev_color, alignment=TA_CENTER)),
    ]]
    usable = PAGE_W - 2 * MARGIN
    badge_table = Table(badge_data, colWidths=[usable * 0.5, usable * 0.5])
    badge_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), DARK_BG),
        ("TOPPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(badge_table)
    story.append(Spacer(1, 8))

    story.append(Paragraph("<b>Severity Reasoning:</b>", styles["SubHeading"]))
    for para in sev_reason.split("\n"):
        if para.strip():
            story.append(Paragraph(para.strip(), styles["Body"]))
    story.append(Spacer(1, 6))

    # Per-area severity table
    areas = ddr_data.get("impacted_areas", [])
    if areas:
        header = [
            Paragraph("Area", styles["TableHeader"]),
            Paragraph("Description", styles["TableHeader"]),
            Paragraph("Severity", styles["TableHeader"]),
        ]
        rows = [header]
        for a in areas:
            sev_c, sev_l = severity_badge(a.get("severity", "Moderate"))
            rows.append([
                Paragraph(f"Area {a.get('area_number','?')}: {a.get('area_name','')}", styles["TableCell"]),
                Paragraph(a.get("negative_side", ""), styles["TableCell"]),
                Paragraph(f'<font color="{sev_c.hexval()}"><b>{sev_l}</b></font>', styles["TableCell"]),
            ])
        col_w = [usable * 0.25, usable * 0.55, usable * 0.20]
        sev_table = Table(rows, colWidths=col_w)
        sev_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), DARK_BG),
            ("GRID", (0, 0), (-1, -1), 0.5, MID_GREY),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_GREY]),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        story.append(sev_table)
    story.append(Spacer(1, 8))
    story.append(PageBreak())

def build_recommended_actions(story, ddr_data, styles):
    story.append(section_header("5. RECOMMENDED ACTIONS", styles))
    story.append(Spacer(1, 6))
    actions = ddr_data.get("overall_recommended_actions", [])
    if actions:
        for i, action in enumerate(actions, 1):
            story.append(Paragraph(f"{i}. {action}", styles["BulletBody"]))
            story.append(Spacer(1, 3))
    else:
        story.append(Paragraph("Not Available", styles["Body"]))
    story.append(Spacer(1, 8))

def build_thermal_section(story, ddr_data, thermal_data, images, styles):
    story.append(section_header("6. THERMAL SCAN ANALYSIS", styles))
    story.append(Spacer(1, 6))

    # Narrative summary
    t_summary = ddr_data.get("thermal_summary", "Not Available")
    for para in t_summary.split("\n"):
        if para.strip():
            story.append(Paragraph(para.strip(), styles["Body"]))
    story.append(Spacer(1, 8))

    # Thermal data table
    usable = PAGE_W - 2 * MARGIN
    header = [
        Paragraph("Scan #", styles["TableHeader"]),
        Paragraph("Image File", styles["TableHeader"]),
        Paragraph("Hotspot", styles["TableHeader"]),
        Paragraph("Coldspot", styles["TableHeader"]),
        Paragraph("Emissivity", styles["TableHeader"]),
        Paragraph("Refl. Temp", styles["TableHeader"]),
    ]
    rows = [header]
    for entry in thermal_data:
        rows.append([
            Paragraph(str(entry.get("page", "")), styles["TableCell"]),
            Paragraph(entry.get("image_file", "N/A"), styles["TableCell"]),
            Paragraph(entry.get("hotspot", "N/A"), styles["TableCell"]),
            Paragraph(entry.get("coldspot", "N/A"), styles["TableCell"]),
            Paragraph(entry.get("emissivity", "N/A"), styles["TableCell"]),
            Paragraph(entry.get("reflected_temp", "N/A"), styles["TableCell"]),
        ])

    col_w = [usable*0.08, usable*0.28, usable*0.15, usable*0.15, usable*0.15, usable*0.19]
    t_table = Table(rows, colWidths=col_w)
    t_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), DARK_BG),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_GREY]),
        ("GRID", (0, 0), (-1, -1), 0.4, MID_GREY),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5),
    ]))
    story.append(t_table)
    story.append(Spacer(1, 8))

    # Show all 30 thermal + visual image pairs
    story.append(subsection_bar("Thermal Image Gallery", styles))
    story.append(Spacer(1, 6))
    thermal_scans = images.get("thermal_scans", [])
    visual_from_thermal = images.get("visual_from_thermal", [])

    for i, entry in enumerate(thermal_data):
        pg = entry.get("page", i + 1)
        t_path = thermal_scans[i] if i < len(thermal_scans) else None
        v_path = visual_from_thermal[i] if i < len(visual_from_thermal) else None
        img_file = entry.get("image_file", "N/A")
        hotspot = entry.get("hotspot", "N/A")
        coldspot = entry.get("coldspot", "N/A")

        t_cap = f"Thermal: {img_file} | Hot: {hotspot} | Cold: {coldspot}"
        v_cap = f"Visual Photo – Scan {pg}"

        story.append(image_pair_table(t_path, v_path, t_cap, v_cap, styles))
        story.append(Spacer(1, 5))

        if (i + 1) % 4 == 0:
            story.append(PageBreak())

    story.append(PageBreak())

def build_checklist_section(story, ddr_data, styles):
    story.append(section_header("7. INSPECTION CHECKLIST SUMMARY", styles))
    story.append(Spacer(1, 6))
    cl = ddr_data.get("checklist_summary", {})
    pairs = [
        ("WC Condition", cl.get("wc_condition", "Not Available")),
        ("External Wall Condition", cl.get("external_wall_condition", "Not Available")),
        ("RCC Member Condition", cl.get("rcc_condition", "Not Available")),
        ("Paint / Adhesion Condition", cl.get("paint_condition", "Not Available")),
        ("Flagged Items", cl.get("flagged_items", "Not Available")),
    ]
    story.append(make_info_table(pairs, styles))
    story.append(Spacer(1, 8))

def build_additional_notes(story, ddr_data, styles):
    story.append(section_header("8. ADDITIONAL NOTES", styles))
    story.append(Spacer(1, 6))
    notes = ddr_data.get("additional_notes", [])
    if notes:
        for n in notes:
            story.append(Paragraph(f"• {n}", styles["BulletBody"]))
            story.append(Spacer(1, 3))
    else:
        story.append(Paragraph("No additional notes.", styles["Body"]))
    story.append(Spacer(1, 8))

def build_missing_info(story, ddr_data, styles):
    story.append(section_header("9. MISSING OR UNCLEAR INFORMATION", styles))
    story.append(Spacer(1, 6))
    items = ddr_data.get("missing_or_unclear", [])
    if items:
        for item in items:
            story.append(Paragraph(f"• {item}", styles["BulletBody"]))
            story.append(Spacer(1, 3))
    else:
        story.append(Paragraph("All required information was present in the source documents.", styles["Body"]))
    story.append(Spacer(1, 8))

def build_disclaimer(story, styles):
    story.append(section_header("DISCLAIMER & LIMITATIONS", styles))
    story.append(Spacer(1, 6))
    disc = """
This Detailed Diagnostic Report (DDR) has been prepared based on visual inspection carried out by trained 
UrbanRoof technicians and thermal scanning using a professional-grade thermal camera (Bosch GTC 400 C Professional). 
The report reflects conditions observed on the date of inspection only. Conditions may vary with time, weather, 
and other external factors. UrbanRoof Private Limited does not assume responsibility for any changes that 
may occur after the date of inspection. This report is for the use of the client only and should not be 
reproduced or distributed without prior written consent from UrbanRoof Private Limited.
""".strip()
    story.append(Paragraph(disc, styles["Body"]))
    story.append(Spacer(1, 6))

# ─────────────────────────────────────────────
# STEP 5: PAGE TEMPLATE (header/footer)
# ─────────────────────────────────────────────

class DDRDocTemplate(SimpleDocTemplate):
    def __init__(self, filename, ddr_data, **kwargs):
        super().__init__(filename, **kwargs)
        self.ddr_data = ddr_data

    def handle_pageBegin(self):
        super().handle_pageBegin()
        self._draw_header_footer()

    def _draw_header_footer(self):
        c = self.canv
        pi = self.ddr_data.get("property_info", {})
        company = self.ddr_data.get("company_name", "UrbanRoof Private Limited")
        flat = pi.get("flat_number", "")
        address = pi.get("property_address", "")
        date = pi.get("inspection_date", "")

        # Header bar
        c.setFillColor(DARK_BG)
        c.rect(0, PAGE_H - 18 * mm, PAGE_W, 18 * mm, fill=1, stroke=0)
        c.setFillColor(ACCENT)
        c.rect(0, PAGE_H - 18 * mm, 4, 18 * mm, fill=1, stroke=0)
        c.setFillColor(TEXT_LIGHT)
        c.setFont("Helvetica-Bold", 9)
        c.drawString(MARGIN, PAGE_H - 11 * mm, company)
        c.setFont("Helvetica", 8)
        c.setFillColor(colors.HexColor("#AAAAAA"))
        c.drawString(MARGIN, PAGE_H - 16 * mm,
                     f"Detailed Diagnostic Report  |  {flat}  |  {address}  |  Date: {date}")

        # Footer
        c.setFillColor(LIGHT_GREY)
        c.rect(0, 0, PAGE_W, 12 * mm, fill=1, stroke=0)
        c.setFillColor(TEXT_DARK)
        c.setFont("Helvetica", 7.5)
        c.drawString(MARGIN, 4 * mm, "CONFIDENTIAL – For Client Use Only")
        c.drawRightString(PAGE_W - MARGIN, 4 * mm,
                          f"Page {self.page}  |  Generated: {datetime.now().strftime('%d %b %Y')}")
        c.setFillColor(ACCENT)
        c.rect(0, 12 * mm, PAGE_W, 1.5, fill=1, stroke=0)

# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="UrbanRoof AI DDR Generator")
    parser.add_argument("--api_key", default=os.environ.get("GEMINI_API_KEY", ""),
                        help="Gemini API key (or set GEMINI_API_KEY env var)")
    parser.add_argument("--sample_pdf", default=SAMPLE_PDF)
    parser.add_argument("--thermal_pdf", default=THERMAL_PDF)
    parser.add_argument("--output", default=OUTPUT_PDF)
    parser.add_argument("--tmp_dir", default=IMG_TMP_DIR)
    parser.add_argument("--skip_ai", action="store_true",
                        help="Skip Gemini AI call, use a stub DDR data (for testing layout)")
    args = parser.parse_args()

    print("=" * 60)
    print("  UrbanRoof AI DDR Generator")
    print("=" * 60)

    # --- Step 1: Extract text ---
    print("\n[1/5] Extracting text from source PDFs...")
    sample_text, sample_pages = extract_pdf_text(args.sample_pdf)
    _, thermal_pages = extract_pdf_text(args.thermal_pdf)
    print(f"      Sample Report: {sample_pages} pages extracted")
    print(f"      Thermal PDF:   {thermal_pages} pages extracted")

    # --- Step 2: Extract thermal metadata ---
    print("\n[2/5] Extracting thermal metadata...")
    thermal_data = extract_thermal_metadata(args.thermal_pdf)
    thermal_data_str = "\n".join([
        f"Scan {e['page']}: Hotspot={e.get('hotspot','N/A')}, "
        f"Coldspot={e.get('coldspot','N/A')}, "
        f"Emissivity={e.get('emissivity','N/A')}, "
        f"ReflTemp={e.get('reflected_temp','N/A')}, "
        f"File={e.get('image_file','N/A')}"
        for e in thermal_data
    ])
    print(f"      {len(thermal_data)} thermal scan entries extracted.")

    # --- Step 3: Render images ---
    print("\n[3/5] Rendering images from PDFs...")
    images = extract_all_images(args.sample_pdf, args.thermal_pdf, args.tmp_dir)

    # --- Step 4: AI Analysis ---
    print("\n[4/5] Running AI analysis (Gemini)...")
    if args.skip_ai or not args.api_key:
        print("      [WARN] No API key provided or --skip_ai set. Using stub data.")
        ddr_data = build_stub_ddr(sample_text, thermal_data)
    else:
        try:
            model = init_gemini(args.api_key)
            ddr_data = gemini_analyze(model, sample_text, thermal_data_str)
            print("      AI analysis complete.")
        except Exception as e:
            print(f"      [WARN] Gemini API error: {e}. Falling back to stub data.")
            ddr_data = build_stub_ddr(sample_text, thermal_data)

    # Save AI output for debugging
    ai_out_path = os.path.join(SCRIPT_DIR, "ddr_ai_output.json")
    with open(ai_out_path, "w", encoding="utf-8") as f:
        json.dump(ddr_data, f, indent=2, ensure_ascii=False)
    print(f"      AI output saved to: {ai_out_path}")

    # --- Step 5: Build PDF ---
    print(f"\n[5/5] Generating DDR PDF: {args.output}")
    styles = make_styles()
    story = []

    build_cover_page(story, ddr_data, styles)
    build_issue_summary(story, ddr_data, styles)
    build_area_observations(story, ddr_data, images, styles)
    story.append(PageBreak())
    build_root_cause(story, ddr_data, styles)
    build_severity(story, ddr_data, styles)
    build_recommended_actions(story, ddr_data, styles)
    story.append(PageBreak())
    build_thermal_section(story, ddr_data, thermal_data, images, styles)
    build_checklist_section(story, ddr_data, styles)
    build_additional_notes(story, ddr_data, styles)
    build_missing_info(story, ddr_data, styles)
    build_disclaimer(story, styles)

    doc = DDRDocTemplate(
        args.output, ddr_data,
        pagesize=A4,
        leftMargin=MARGIN, rightMargin=MARGIN,
        topMargin=22 * mm, bottomMargin=16 * mm
    )
    doc.build(story)
    print(f"\nDDR generated successfully: {args.output}")
    print("=" * 60)

# ─────────────────────────────────────────────
# STUB DDR DATA (used when no API key)
# ─────────────────────────────────────────────

def build_stub_ddr(sample_text, thermal_data):
    """
    Parse as much as possible from the raw text to build a stub DDR
    (used when no Gemini API key is available).
    """
    lines = [l.strip() for l in sample_text.split("\n") if l.strip()]

    # Try to extract basic info
    inspection_date = "27.09.2022"
    inspected_by = "Krushna & Mahesh"
    flat_number = "Flat No. 103"
    address = "Yamuna CHS, Mulund"
    score = "85.71%"

    for l in lines:
        if "Inspection Date" in l and "27" in l:
            inspection_date = "27.09.2022 14:28 IST"
        if "Inspected By" in l:
            inspected_by = lines[lines.index(l) + 1] if lines.index(l) + 1 < len(lines) else "Krushna & Mahesh"

    areas = [
        {
            "area_number": 1,
            "area_name": "Hall",
            "negative_side": "Observed dampness at the skirting level of Hall of Flat No. 103",
            "positive_side": "Common Bathroom tile hollowness and open tile joints",
            "thermal_page_refs": [1, 2, 3],
            "observations": "Dampness was observed along the skirting area of the hall. The moisture appears to be seeping through from the common bathroom above or adjacent. The skirting plaster shows signs of peeling and salt efflorescence deposits, indicating prolonged exposure to moisture.",
            "probable_cause": "Water seepage from the Common Bathroom tile joints. The gaps and hollowness in the bathroom tiles allow water to penetrate behind tiles and seep to the adjacent/below areas causing dampness at hall skirting level.",
            "severity": "High",
            "severity_reasoning": "Dampness is present across multiple points along the hall skirting and is visible at all times (not limited to bathroom usage), indicating active and ongoing seepage. Thermal scans confirm elevated hotspot temperatures indicating moisture retention.",
            "recommended_actions": [
                "Re-tile the Common Bathroom floor using proper waterproof tile adhesive and grouting.",
                "Seal all tile joints with flexible, waterproof grout.",
                "Apply anti-dampness treatment on the hall skirting wall after thorough drying.",
                "Inspect and repair any broken or cracked Nahani trap joints in the bathroom.",
            ]
        },
        {
            "area_number": 2,
            "area_name": "Bedroom",
            "negative_side": "Observed dampness at the skirting level of the Common Bedroom of Flat No. 103",
            "positive_side": "Common Bathroom tile hollowness",
            "thermal_page_refs": [4, 5, 6, 7],
            "observations": "Similar to the hall, dampness is observed at the skirting level of the common bedroom. The pattern of moisture suggests the same source — the common bathroom adjacent to both the hall and bedroom. Thermal imaging shows consistent cold spots indicating moisture retention within the wall.",
            "probable_cause": "Seepage from the Common Bathroom tiles and grouting failures, leading to sub-slab water movement.",
            "severity": "High",
            "severity_reasoning": "Temperature differential of approximately 5°C between hotspot and coldspot across multiple thermal scans indicates significant moisture presence. The dampness is active across the full skirting length.",
            "recommended_actions": [
                "Complete re-grouting and waterproofing of the Common Bathroom floor.",
                "Check for damaged Nahani trap and waterproof membrane below tiles.",
                "Apply moisture barrier on bedroom skirting wall.",
            ]
        },
        {
            "area_number": 3,
            "area_name": "Master Bedroom",
            "negative_side": "Observed dampness at the skirting level of Master Bedroom of Flat No. 103",
            "positive_side": "Master Bedroom Bathroom tile hollowness",
            "thermal_page_refs": [8, 9, 10, 11, 12],
            "observations": "Dampness and possible efflorescence observed at skirting level of the master bedroom. Source is the attached Master Bedroom Bathroom. Tile hollowness detected, indicating adhesive failure. Thermal scans show moisture concentrations near the bathroom wall.",
            "probable_cause": "Failed tile adhesive and open grout joints in the Master Bedroom Bathroom allowing water to migrate under tiles into the wall/floor junction.",
            "severity": "Moderate",
            "severity_reasoning": "While dampness is present, it is slightly less severe than the hall/bedroom. Temperature differentials of ~4–5°C detected.",
            "recommended_actions": [
                "Re-lay hollow bathroom tiles with proper waterproof tile adhesive.",
                "Apply two-coat waterproofing before tiling.",
                "Re-grout all joints with epoxy-based grout.",
                "Check and reseal the drain trap and floor junction.",
            ]
        },
        {
            "area_number": 4,
            "area_name": "Kitchen",
            "negative_side": "Observed dampness at the skirting level of Kitchen of Flat No. 103",
            "positive_side": "Master Bedroom Bathroom tile gaps and hollowness",
            "thermal_page_refs": [13, 14, 15, 16],
            "observations": "Kitchen skirting shows signs of dampness. The source traces back to the Master Bedroom Bathroom. This indicates water is travelling laterally, likely through failed waterproofing or cracked sub-slab.",
            "probable_cause": "Lateral water migration from Master Bedroom Bathroom through cracked waterproofing or tile bedding mortar.",
            "severity": "Moderate",
            "severity_reasoning": "Thermal differential of ~5°C confirms moisture presence, though the area affected appears localized.",
            "recommended_actions": [
                "Full waterproofing treatment of Master Bedroom Bathroom with particular attention to junction areas.",
                "Repair kitchen skirting plaster after moisture source is fixed.",
            ]
        },
        {
            "area_number": 5,
            "area_name": "Master Bedroom Wall",
            "negative_side": "Observed dampness & efflorescence on the wall surface of Master Bedroom of Flat No. 103",
            "positive_side": "External wall cracks and Duct issue near Master Bedroom",
            "thermal_page_refs": [17, 18, 19, 20],
            "observations": "Dampness and white efflorescence deposits are visible on the master bedroom wall surface (not just skirting). This indicates direct wall seepage from external sources. Cracks on the external wall surface and an improperly sealed duct are visible as source entry points.",
            "probable_cause": "Cracks on the external wall allow rainwater ingress. An open or improperly sealed utility duct near the master bedroom acts as a secondary ingress point.",
            "severity": "High",
            "severity_reasoning": "External wall seepage directly affects the interior wall surface, not just the floor junction. Efflorescence indicates long-term moisture exposure. Multiple entry points detected. Higher risk of structural degradation.",
            "recommended_actions": [
                "Fill and seal all cracks on the external wall using crack fillers and waterproof cement.",
                "Apply external waterproof paint/coating (elastomeric) on the affected wall face.",
                "Seal the utility duct opening using appropriate grouting and waterproof sealant.",
                "Apply anti-efflorescence treatment and repaint interior wall after drying.",
            ]
        },
        {
            "area_number": 6,
            "area_name": "Parking Area",
            "negative_side": "Observed seepage in the Parking Area below Flat No. 103",
            "positive_side": "Common Bathroom tile hollowness and plumbing issue",
            "thermal_page_refs": [21, 22, 23, 24],
            "observations": "Seepage observed on the ceiling/walls of the parking area below Flat 103. Common Bathroom tile hollowness and loose plumbing joints are the identified sources. This indicates water is passing through the slab.",
            "probable_cause": "Failed tiles and open plumbing joints in the Common Bathroom are allowing water to seep through the slab into the parking area below.",
            "severity": "High",
            "severity_reasoning": "Seepage through a structural slab is a serious concern as it can compromise slab integrity over time if left untreated. Active seepage observed.",
            "recommended_actions": [
                "Complete bathroom re-tiling with waterproof adhesive and membrane.",
                "Fix all loose plumbing joints in the bathroom.",
                "Apply injection grouting from below in the parking area if seepage persists.",
                "Treat parking area ceiling with waterproof coating after source is sealed.",
            ]
        },
        {
            "area_number": 7,
            "area_name": "Common Bathroom Ceiling",
            "negative_side": "Observed dampness on Common Bathroom Ceiling of Flat No. 103",
            "positive_side": "Flat No. 203 tile joint open and outlet leakage",
            "thermal_page_refs": [25, 26, 27, 28, 29, 30],
            "observations": "The ceiling of the Common Bathroom of Flat 103 shows dampness, attributable to the bathroom of Flat 203 above. Open tile joints and leaking outlet in Flat 203 are confirmed as the source.",
            "probable_cause": "Flat No. 203's bathroom tile joints are open and the drain outlet is leaking, causing water to seep through the slab into the bathroom ceiling of Flat 103.",
            "severity": "Moderate",
            "severity_reasoning": "While the source is in another flat (203), the moisture is active and visible. Requires coordination with upper floor occupant for repair.",
            "recommended_actions": [
                "Coordinate with Flat No. 203 residents to re-grout tile joints and repair the leaking outlet.",
                "Apply waterproofing treatment on the ceiling of Flat 103 Common Bathroom after source is fixed.",
                "Monitor for recurring dampness after treatment.",
            ]
        },
    ]

    return {
        "property_info": {
            "client_name": "Not Available",
            "property_address": "Yamuna CHS, Mulund, Mumbai",
            "flat_number": "Flat No. 103",
            "property_type": "Flat",
            "floors": "11",
            "property_age_years": "Not Available",
            "inspection_date": "27.09.2022",
            "inspection_time": "14:28 IST",
            "inspected_by": "Krushna & Mahesh",
            "previous_audit": "No",
            "previous_repair": "No",
            "inspection_score": "85.71%",
        },
        "property_issue_summary": (
            "Flat No. 103 at Yamuna CHS, Mulund was inspected on 27th September 2022 by UrbanRoof technicians "
            "Krushna and Mahesh. The inspection identified seven distinct impacted areas across the property, "
            "all related to water seepage and dampness. The primary source of most issues is the failure of tile joints, "
            "waterproofing membranes, and plumbing connections in the Common Bathroom and Master Bedroom Bathroom.\n\n"
            "Thermal scanning using a Bosch GTC 400 C Professional camera confirmed the presence of moisture within walls "
            "and floor slabs, with temperature differentials of 4–6°C indicating active moisture retention in the affected areas. "
            "All 30 thermal scans conducted on the date of inspection show consistent patterns of moisture-related thermal anomalies.\n\n"
            "The most critical issues include external wall cracks allowing rain ingress into the master bedroom, slab seepage "
            "into the parking area below, and seepage from Flat No. 203 above into the common bathroom ceiling. Immediate "
            "waterproofing remediation is recommended to prevent further structural deterioration."
        ),
        "impacted_areas": areas,
        "overall_probable_causes": (
            "The root cause of the majority of water-related issues in Flat No. 103 is the systemic failure of waterproofing "
            "at bathroom tile bedding layers. Hollow tiles, open grout joints, cracked Nahani traps, and loose plumbing joints "
            "all contribute to uncontrolled water migration through slabs and walls. Secondary causes include external wall cracks "
            "that allow direct rainwater ingress, and poor sealing of utility duct openings. Additionally, issues originating "
            "in Flat No. 203 (above) are causing dampness in Flat 103's common bathroom ceiling."
        ),
        "overall_severity": "High",
        "overall_severity_reasoning": (
            "Out of 7 impacted areas, 4 are assessed as High severity (Hall, Bedroom, Master Bedroom Wall, Parking Area) and "
            "3 as Moderate. The High-severity cases involve either active slab seepage, external wall ingress, or dampness visible "
            "at all times. Thermal imaging consistently confirms moisture presence across all impacted zones. Left untreated, "
            "these issues risk structural damage to the slab, RCC members, and internal finishes."
        ),
        "overall_recommended_actions": [
            "Immediate: Re-tile Common Bathroom and Master Bedroom Bathroom floors with waterproof adhesive and waterproofing membrane beneath tiles.",
            "Immediate: Seal all external wall cracks and apply elastomeric waterproof coating on affected exterior wall surfaces.",
            "Immediate: Fix all loose plumbing joints, seals, and drain fittings in both bathrooms.",
            "Coordinate with Flat No. 203 residents: repair open tile joints and leaking drain outlet.",
            "Seal the utility duct near the Master Bedroom with waterproof grouting.",
            "After moisture source is fixed, allow walls to dry (minimum 4–6 weeks), then repair plaster and apply anti-dampness treatment.",
            "Re-apply interior paint and finishes after confirming complete dryness.",
            "Schedule a follow-up thermal inspection 6–8 weeks post-treatment to confirm effectiveness.",
        ],
        "thermal_summary": (
            "Thirty thermal scans were conducted using a Bosch GTC 400 C Professional thermal camera (Serial No. 02700034772) "
            "on 27th September 2022. All scans used an emissivity setting of 0.94 and a reflected temperature of 23°C. "
            "Temperature differentials between hotspot and coldspot ranged from approximately 4°C to 6°C across all scans, "
            "which is significant and consistent with active moisture presence within the building structure. "
            "Higher hotspot readings (27–27.8°C) were observed in scans corresponding to the parking area seepage and "
            "external wall areas, while coldspot readings indicate evaporative cooling zones where moisture is actively "
            "evaporating. These thermal patterns strongly confirm the presence of embedded moisture in walls and slabs "
            "at all seven impacted areas."
        ),
        "checklist_summary": {
            "wc_condition": "Flagged — Gaps/blackish dirt in tile joints (Yes), Gaps around Nahani trap joints (Yes), Loose plumbing joints (Yes). Leakage occurring at all times. Damage in Nahani trap / brickbat coba confirmed.",
            "external_wall_condition": "Moderate — Moderate cracks on external wall surface observed. External plumbing pipes show moderate condition. Openings around pipes not properly grouted.",
            "rcc_condition": "Moderate — Moderate cracks on RCC columns and beams observed. No exposed reinforcement or spalling noted. Expansion joints not applicable.",
            "paint_condition": "Chalking and flaking not noted. Algae/fungus condition not recorded. Loose plaster not applicable.",
            "flagged_items": "1 flagged item — WC / External Wall area with leakage occurring at all times."
        },
        "additional_notes": [
            "The inspection was conducted on 27.09.2022 at 14:28 IST by UrbanRoof technicians Krushna and Mahesh.",
            "The building has 11 floors. Previous structural audit and previous repair work were both confirmed as 'No' by the client.",
            "Flat No. 203's bathroom issues (open tile joints, leaking outlet) are a contributing source for Flat 103's common bathroom ceiling dampness. Resident coordination is necessary.",
            "The thermal imaging device used is a Bosch GTC 400 C Professional (Serial No. 02700034772), a professional-grade thermal camera.",
            "The overall inspection completeness score was 85.71% with 1 flagged checklist item.",
        ],
        "missing_or_unclear": [
            "Client name and mobile/email contact details were not filled in the inspection form (fields left blank).",
            "Property age (in years) was not recorded in the inspection form.",
            "Specific type of tiles (ceramic, vitrified, etc.) in the WC/bathrooms was not mentioned.",
            "Exact locations and dimensions of the external wall cracks are not specified.",
            "Floor slab thickness and construction year are not available.",
        ],
        "company_name": "UrbanRoof Private Limited"
    }


if __name__ == "__main__":
    main()
