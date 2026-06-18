import fitz

def extract_thermal_info(pdf_path):
    print(f"=== Extracting {pdf_path} ===")
    doc = fitz.open(pdf_path)
    print("Page Count:", len(doc))
    for i in range(len(doc)):
        text = doc[i].get_text()
        print(f"\n--- Page {i+1} ---")
        lines = [line.strip() for line in text.split('\n') if line.strip()]
        print("Lines:", lines)

if __name__ == "__main__":
    extract_thermal_info("C:/Users/khule/OneDrive/Desktop/Project_Company/Thermal Images.pdf")
