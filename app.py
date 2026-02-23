import io
import re
from urllib.parse import urlparse

import cv2
import fitz  # PyMuPDF for PDF scanning
import joblib
import numpy as np
from PIL import Image
from flask import Flask, render_template, request

app = Flask(__name__)

# Load trained NLP model
try:
    model = joblib.load("phishing_model.pkl")
    vectorizer = joblib.load("vectorizer.pkl")
except Exception as e:
    print(f"Error loading models: {e}. Ensure .pkl files are in the same directory.")


# ---------- ADVANCED LINK ANALYZER ----------
def advanced_url_analyzer(url):
    score = 0
    parsed = urlparse(url)
    domain = parsed.netloc.lower()

    # 1. Structural Checks
    impersonation_terms = ["secure", "account", "verify", "login", "bank", "support"]
    if any(term in domain for term in impersonation_terms):
        score += 40

    # 2. Check for URL Shorteners (Common in Phishing)
    shorteners = ["bit.ly", "t.co", "tinyurl.com", "rebrand.ly", "is.gd"]
    if any(s in domain for s in shorteners):
        score += 30

    # 3. Technical red flags
    if re.search(r"\d+\.\d+\.\d+\.\d+", domain): score += 30  # IP instead of domain
    if domain.count(".") > 3: score += 15
    if domain.endswith((".xyz", ".click", ".top", ".secure", ".zip")): score += 20

    return min(score, 100)


# ---------- PDF THREAT DETECTION ----------
def scan_pdf_for_threats(file_storage):
    urls = []
    has_js = False
    try:
        pdf_bytes = file_storage.read()
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")

        for page in doc:
            # Extract URLs
            links = page.get_links()
            for link in links:
                if "uri" in link:
                    urls.append(link["uri"])

            # Check for Embedded Javascript (Common Malware/Phishing tactic)
            if "/JS" in page.get_text("raw") or "/JavaScript" in page.get_text("raw"):
                has_js = True

        return list(set(urls)), has_js
    except Exception as e:
        print(f"PDF Analysis Error: {e}")
        return [], False


# ---------- ROBUST QR EXTRACTION ----------
def extract_qr_urls_from_image(file_storage):
    try:
        img_bytes = file_storage.read()
        pil_img = Image.open(io.BytesIO(img_bytes)).convert("RGB")

        # Pre-processing for better detection
        img = np.array(pil_img)
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

        detector = cv2.QRCodeDetector()
        urls = []

        # Try multi-decode first
        retval, decoded_info, _, _ = detector.detectAndDecodeMulti(gray)
        if retval:
            for d in decoded_info:
                if d: urls.append(d)
        else:
            # Fallback to single decode
            data, _, _ = detector.detectAndDecode(gray)
            if data: urls.append(data)

        return [u for u in urls if re.match(r"https?://", u)]
    except:
        return []


# ---------- MAIN ROUTE ----------
@app.route("/", methods=["GET", "POST"])
def index():
    prediction, probability, note = None, None, None

    if request.method == "POST":
        scan_type = request.form.get("scan_type")
        input_text = request.form.get("input_text", "")
        uploaded_file = request.files.get("image_file")  # Used for both Images and PDFs

        found_urls = re.findall(r"https?://\S+", input_text)
        pdf_has_js = False

        # 1. Process File Uploads (PDF or Image)
        if uploaded_file and uploaded_file.filename:
            ext = uploaded_file.filename.lower().split('.')[-1]

            if ext == 'pdf':
                pdf_urls, pdf_has_js = scan_pdf_for_threats(uploaded_file)
                found_urls.extend(pdf_urls)
                note = "PDF scanned for links and scripts."
            else:
                qr_urls = extract_qr_urls_from_image(uploaded_file)
                found_urls.extend(qr_urls)
                note = "QR code analyzed."

        # 2. Advanced Scoring Logic
        nlp_risk = 0
        if scan_type in ["email", "sms"] and input_text:
            vec = vectorizer.transform([input_text])
            nlp_risk = model.predict_proba(vec)[0][1] * 100

        # 3. Calculate URL Risk (Take the highest risk found, don't just sum them)
        max_url_risk = 0
        for url in found_urls:
            risk = advanced_url_analyzer(url)
            if risk > max_url_risk:
                max_url_risk = risk

        # 4. Final Aggregation
        # Weighted Average: 60% Content, 40% URL Risk
        total_risk = (nlp_risk * 0.6) + (max_url_risk * 0.4)

        # Immediate Overrides
        if pdf_has_js: total_risk = 99; note = "DANGER: PDF contains embedded scripts!"
        if total_risk < 60 and any(word in input_text.lower() for word in ["verify", "urgent"]):
            total_risk += 20  # Contextual boost

        total_risk = min(total_risk, 99)
        prediction = "PHISHING ⚠️" if total_risk >= 65 else "LEGITIMATE ✅"
        probability = round(total_risk, 2)

    return render_template("index.html", prediction=prediction, probability=probability, note=note)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=1234, debug=True)