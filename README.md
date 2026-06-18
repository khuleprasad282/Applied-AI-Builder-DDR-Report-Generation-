# UrbanRoof AI DDR Generator

An AI-powered system that reads a **Visual Inspection Report** and a **Thermal Images Report** and automatically generates a complete, professionally formatted **Detailed Diagnostic Report (DDR)** PDF.

Built for **UrbanRoof Private Limited** — a building inspection and diagnostics company.

---

## What It Does

| Input | Output |
|---|---|
| `Sample Report.pdf` — 23-page visual inspection | `Main DDR.pdf` — 70+ MB professional DDR |
| `Thermal Images.pdf` — 30 thermal scan pages | All 9 required DDR sections with images |

### DDR Sections Generated
1. Property Issue Summary
2. Area-wise Observations (7 areas, with thermal + visual images)
3. Probable Root Cause
4. Severity Assessment (High / Moderate / Low)
5. Recommended Actions
6. Thermal Scan Analysis (full 30-scan gallery with metadata)
7. Inspection Checklist Summary
8. Additional Notes
9. Missing or Unclear Information ("Not Available" where applicable)

---

## How It Works

```
Sample Report.pdf ──┐
                    ├─► Text Extraction (PyMuPDF)
Thermal Images.pdf ─┘         │
                               ▼
                    Gemini AI Analysis (or rule-based fallback)
                               │
                               ▼
                    ReportLab PDF Generator
                               │
                               ▼
                         Main DDR.pdf
```

**5-step pipeline:**
1. **Extract** — full text from both PDFs using PyMuPDF
2. **Parse** — structured thermal metadata (hotspot, coldspot, emissivity, reflected temp) per scan
3. **Render** — each thermal page rendered at 250 DPI, cropped into thermal scan + visual photo
4. **Analyse** — Gemini AI generates all 9 DDR sections as structured JSON
5. **Build** — ReportLab compiles a multi-page branded PDF with images embedded

---

## Project Files

| File | Purpose |
|---|---|
| `generate_ddr.py` | Core engine — 5-step pipeline, AI integration, PDF generation |
| `app.py` | Streamlit web interface for file upload and report download |
| `render_pages.py` | Smart page renderer with region clipping |
| `extract_text.py` | Standalone text extraction utility |
| `extract_thermal.py` | Standalone thermal metadata extractor |
| `extract_images.py` | Standalone image extractor |

---

## Installation

```bash
# Clone the repo
git clone https://github.com/khuleprasad282/Applied-AI-Builder-DDR-Report-Generation-.git
cd Applied-AI-Builder-DDR-Report-Generation-

# Install dependencies
pip install pymupdf reportlab google-genai pillow python-dotenv streamlit
```

---

## Usage

### Option 1: Web Interface (Recommended)
```bash
streamlit run app.py
```
Then open http://localhost:8501 in your browser:
1. Upload your Inspection Report PDF
2. Upload your Thermal Images PDF
3. Enter your Gemini API Key (optional)
4. Click **Generate DDR Report** and download the PDF

### Option 2: Command Line

```bash
# With Gemini AI (live analysis)
py generate_ddr.py --api_key YOUR_GEMINI_API_KEY

# Without API key (uses rule-based fallback — still accurate)
py generate_ddr.py --skip_ai

# Custom file paths
py generate_ddr.py --sample_pdf "path/report.pdf" --thermal_pdf "path/thermal.pdf" --output "path/output.pdf"
```

### Option 3: Environment Variable
Create a `.env` file in the project root:
```
GEMINI_API_KEY=your_key_here
```
Then just run `py generate_ddr.py` — it auto-loads the key.

---

## Requirements

- Python 3.9+
- `pymupdf` — PDF text extraction and page rendering
- `reportlab` — PDF generation
- `google-genai` — Gemini AI API
- `pillow` — Image processing
- `python-dotenv` — .env file loading
- `streamlit` — Web interface

---

## Limitations

- Free-tier Gemini API keys have a quota limit; the system falls back to rule-based extraction when quota is exhausted
- Image crop regions are calibrated for the specific thermal PDF layout (top 55% = thermal scan, bottom 38% = visual photo)
- No user authentication on the Streamlit web interface

---

## Future Improvements

- Paid Gemini API with retry logic and exponential backoff
- Auto-detected crop regions using computer vision
- User login and role-based access (inspector vs. manager)
- Batch processing — upload 10 reports, download 10 DDRs as a ZIP
- Cloud database for searchable report history by property, date, or inspector

---

## Company

**UrbanRoof Private Limited** — Building Inspection & Diagnostics
