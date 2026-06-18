import fitz  # PyMuPDF

def extract_pdf_info(pdf_path):
    print(f"=== Extracting {pdf_path} ===")
    doc = fitz.open(pdf_path)
    print("Page Count:", len(doc))
    for i in range(min(12, len(doc))):
        print(f"\n--- Page {i+1} ---")
        text = doc[i].get_text()
        print(text[:1000])  # print first 1000 chars

if __name__ == "__main__":
    extract_pdf_info("C:/Users/khule/OneDrive/Desktop/Project_Company/Sample Report.pdf")
