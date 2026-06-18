import os
import subprocess
import streamlit as st
import shutil

# Configure Streamlit page
st.set_page_config(
    page_title="UrbanRoof AI DDR Generator",
    page_icon="🏢",
    layout="centered"
)

# Constants
TMP_DIR = "streamlit_tmp"
OUTPUT_PDF = os.path.join(TMP_DIR, "Generated_DDR.pdf")

def setup_tmp_dir():
    if not os.path.exists(TMP_DIR):
        os.makedirs(TMP_DIR)

def cleanup_tmp_dir():
    if os.path.exists(TMP_DIR):
        shutil.rmtree(TMP_DIR)

# App UI
st.title("🏢 UrbanRoof AI DDR Generator")
st.markdown("Upload your Inspection Report and Thermal Images to generate a Detailed Diagnostic Report (DDR).")

setup_tmp_dir()

# File Uploaders
col1, col2 = st.columns(2)
with col1:
    sample_file = st.file_uploader("Upload Inspection Report (PDF)", type=["pdf"])
with col2:
    thermal_file = st.file_uploader("Upload Thermal Images (PDF)", type=["pdf"])

# API Key
st.markdown("---")
api_key = st.text_input("Gemini API Key (Optional, uses fallback if left blank or quota exceeded)", type="password")

st.markdown("---")
generate_btn = st.button("🚀 Generate DDR Report", use_container_width=True)

if generate_btn:
    if not sample_file or not thermal_file:
        st.error("Please upload both the Inspection Report and the Thermal Images PDFs.")
    else:
        # Save uploaded files temporarily
        sample_path = os.path.join(TMP_DIR, sample_file.name)
        thermal_path = os.path.join(TMP_DIR, thermal_file.name)
        
        with open(sample_path, "wb") as f:
            f.write(sample_file.getbuffer())
        with open(thermal_path, "wb") as f:
            f.write(thermal_file.getbuffer())
            
        st.info("Generating report... This process extracts images and texts and may take a minute. Please wait.")
        
        # Build the command to run the existing generator
        # Pass the newly saved files as arguments to generate_ddr.py
        cmd = [
            "python", "generate_ddr.py",
            "--sample_pdf", sample_path,
            "--thermal_pdf", thermal_path,
            "--output", OUTPUT_PDF
        ]
        
        # If the user provided an API key in the UI, pass it.
        # Otherwise, the script will use the one in .env or fallback to stub.
        if api_key.strip():
            cmd.extend(["--api_key", api_key.strip()])

        # Run the command
        with st.spinner("Processing documents & rendering PDF..."):
            try:
                # Use subprocess to run the generator cleanly
                result = subprocess.run(
                    cmd, 
                    capture_output=True, 
                    text=True, 
                    check=True
                )
                
                # Check if the output file was actually created
                if os.path.exists(OUTPUT_PDF):
                    st.success("✅ DDR Report Generated Successfully!")
                    
                    with open(OUTPUT_PDF, "rb") as f:
                        pdf_bytes = f.read()
                    
                    st.download_button(
                        label="⬇️ Download Main DDR.pdf",
                        data=pdf_bytes,
                        file_name="Main DDR.pdf",
                        mime="application/pdf",
                        use_container_width=True
                    )
                else:
                    st.error("Generation completed, but the output file was not found.")
                    st.code(result.stdout)
                    
            except subprocess.CalledProcessError as e:
                st.error("An error occurred during generation.")
                st.code(e.stderr)
                st.code(e.stdout)

# Add a little footer
st.markdown("---")
st.caption("UrbanRoof Private Limited • AI Diagnostics System")
