"""
Smart image extractor:
- Renders each page of Thermal Images.pdf as a full-page PNG (600 DPI)
- Crops the TOP half as the thermal scan and BOTTOM half as the visual photo
- Renders the appendix pages (11-23) of Sample Report.pdf to get visual photos

Saves to:
  extracted_images/thermal_rendered/  -> full page renders
  extracted_images/thermal_only/      -> top-half thermal scans
  extracted_images/visual_only/       -> bottom-half visual photos from thermal pdf
  extracted_images/sample_appendix/   -> per-page renders of Sample Report appendix
"""

import os
import fitz  # PyMuPDF

BASE = "C:/Users/khule/OneDrive/Desktop/Project_Company"

def ensure(path):
    os.makedirs(path, exist_ok=True)
    return path

def render_pdf_page_to_png(page, output_path, dpi=150):
    mat = fitz.Matrix(dpi / 72, dpi / 72)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    pix.save(output_path)

def crop_top_half(page, output_path, dpi=150):
    """Render only the top ~55% of a page (thermal image area)."""
    mat = fitz.Matrix(dpi / 72, dpi / 72)
    w_pt = page.rect.width
    h_pt = page.rect.height
    clip = fitz.Rect(0, 0, w_pt, h_pt * 0.55)
    pix = page.get_pixmap(matrix=mat, alpha=False, clip=clip)
    pix.save(output_path)

def crop_bottom_half(page, output_path, dpi=150):
    """Render only the bottom ~40% of a page (visual/real photo area)."""
    mat = fitz.Matrix(dpi / 72, dpi / 72)
    w_pt = page.rect.width
    h_pt = page.rect.height
    clip = fitz.Rect(0, h_pt * 0.58, w_pt, h_pt)
    pix = page.get_pixmap(matrix=mat, alpha=False, clip=clip)
    pix.save(output_path)

# --- 1. Process Thermal Images.pdf ---
thermal_pdf = fitz.open(f"{BASE}/Thermal Images.pdf")
print(f"Thermal Images.pdf: {len(thermal_pdf)} pages")

thermal_dir = ensure(f"{BASE}/extracted_images/thermal_only")
visual_dir  = ensure(f"{BASE}/extracted_images/visual_from_thermal")
full_dir    = ensure(f"{BASE}/extracted_images/thermal_full_pages")

for i, page in enumerate(thermal_pdf):
    page_num = i + 1
    # Full page
    full_path = f"{full_dir}/page_{page_num:02d}.png"
    render_pdf_page_to_png(page, full_path)

    # Top half = thermal scan
    t_path = f"{thermal_dir}/thermal_{page_num:02d}.png"
    crop_top_half(page, t_path)

    # Bottom half = visual/real photo
    v_path = f"{visual_dir}/visual_{page_num:02d}.png"
    crop_bottom_half(page, v_path)

    print(f"  Page {page_num}: rendered full + thermal + visual crops")

print(f"\nDone. Thermal scans in: {thermal_dir}")
print(f"Visual (from thermal PDF) in: {visual_dir}")
print(f"Full pages in: {full_dir}")

# --- 2. Process Sample Report.pdf appendix pages (pages 11-23) ---
sample_pdf = fitz.open(f"{BASE}/Sample Report.pdf")
print(f"\nSample Report.pdf: {len(sample_pdf)} pages")

sample_dir = ensure(f"{BASE}/extracted_images/sample_appendix")

# Pages 11 to 23 (0-indexed: 10 to 22) are photo appendix pages
for i in range(10, len(sample_pdf)):
    page_num = i + 1
    page = sample_pdf[i]
    out_path = f"{sample_dir}/sample_page_{page_num:02d}.png"
    render_pdf_page_to_png(page, out_path)
    print(f"  Sample page {page_num}: saved to {out_path}")

print(f"\nDone. Sample appendix pages in: {sample_dir}")
print("\nAll images extracted successfully!")
