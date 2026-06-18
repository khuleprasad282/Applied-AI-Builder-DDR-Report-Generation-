import os
import fitz

def extract_images_from_pdf(pdf_path, output_dir):
    os.makedirs(output_dir, exist_ok=True)
    doc = fitz.open(pdf_path)
    print(f"Extracting images from {pdf_path} into {output_dir}...")
    img_count = 0
    for page_num in range(len(doc)):
        page = doc[page_num]
        image_list = page.get_images()
        print(f"Page {page_num+1} has {len(image_list)} images.")
        for image_index, img in enumerate(image_list):
            xref = img[0]
            base_image = doc.extract_image(xref)
            image_bytes = base_image["image"]
            image_ext = base_image["ext"]
            img_name = f"page_{page_num+1}_img_{image_index+1}_xref_{xref}.{image_ext}"
            with open(os.path.join(output_dir, img_name), "wb") as f:
                f.write(image_bytes)
            img_count += 1
    print(f"Total extracted: {img_count}")

if __name__ == "__main__":
    extract_images_from_pdf(
        "C:/Users/khule/OneDrive/Desktop/Project_Company/Sample Report.pdf",
        "C:/Users/khule/OneDrive/Desktop/Project_Company/extracted_images/sample_report"
    )
    extract_images_from_pdf(
        "C:/Users/khule/OneDrive/Desktop/Project_Company/Thermal Images.pdf",
        "C:/Users/khule/OneDrive/Desktop/Project_Company/extracted_images/thermal_images"
    )
