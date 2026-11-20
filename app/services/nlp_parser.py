import io
import re
import zipfile
from pypdf import PdfReader
from docx import Document
from app.config import SKILL_TAXONOMY, SKILL_TO_CATEGORY, ALL_SKILLS

MAX_UPLOAD_BYTES = 5 * 1024 * 1024        # 5 MB
MAX_DOCX_UNCOMPRESSED_BYTES = 20 * 1024 * 1024  # 20 MB zip-bomb guard
ALLOWED_RESUME_EXTENSIONS = {"pdf", "docx", "txt"}


def validate_and_extract_text_from_file(file_storage):
    """
    Validates file extension, byte size, and magic-byte/archive signatures,
    then safely extracts plain text from PDF, DOCX, or TXT uploads in memory.
    """
    if not file_storage or not file_storage.filename:
        raise ValueError("No file selected.")

    filename = file_storage.filename.strip()
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_RESUME_EXTENSIONS:
        raise ValueError("Unsupported file format. Please upload PDF, DOCX, or TXT.")

    raw_bytes = file_storage.stream.read(MAX_UPLOAD_BYTES + 1)
    if not raw_bytes:
        raise ValueError("Uploaded file is empty.")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("File exceeds the maximum allowed size of 5 MB.")

    text = ""
    try:
        if ext == "pdf":
            if not raw_bytes.startswith(b"%PDF-"):
                raise ValueError("Invalid PDF file signature. Please upload a genuine PDF document.")
            reader = PdfReader(io.BytesIO(raw_bytes))
            if len(reader.pages) > 50:
                raise ValueError("PDF exceeds the 50-page resume limit.")
            parts = []
            for page in reader.pages:
                page_text = page.extract_text()
                if page_text:
                    parts.append(page_text)
            text = "\n".join(parts)

        elif ext == "docx":
            if not raw_bytes.startswith(b"PK\x03\x04"):
                raise ValueError("Invalid DOCX file signature. Please upload a genuine Word (.docx) document.")
            buf = io.BytesIO(raw_bytes)
            with zipfile.ZipFile(buf, "r") as zf:
                names = set(zf.namelist())
                if "word/document.xml" not in names:
                    raise ValueError("Invalid DOCX structure: missing document body.")
                total_uncompressed = sum(info.file_size for info in zf.infolist())
                if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise ValueError("DOCX archive uncompressed content exceeds safety limits.")
            buf.seek(0)
            doc = Document(buf)
            paragraphs = [p.text for p in doc.paragraphs if p.text]
            for table in doc.tables:
                for row in table.rows:
                    for cell in row.cells:
                        if cell.text and cell.text.strip():
                            paragraphs.append(cell.text.strip())
            text = "\n".join(paragraphs)

        elif ext == "txt":
            if b"\x00" in raw_bytes:
                raise ValueError("Binary content detected in TXT upload. Please upload plain text only.")
            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                text = raw_bytes.decode("latin-1", errors="ignore")
    except ValueError:
        raise
    except Exception:
        raise ValueError(f"Could not parse the uploaded {ext.upper()} document. Please ensure it is valid and unencrypted.")

    clean_text = text.strip()
    if not clean_text:
        raise ValueError("Could not extract readable text from document. Ensure it is not an image-only scan.")

    return clean_text


# Preserve backward-compatible function name
def extract_text_from_file(file_storage):
    return validate_and_extract_text_from_file(file_storage)


def parse_and_extract_skills(raw_text, extra_skills=None):
    """
    Transparent Rule-Based NLP Skill Extraction Engine:
    - Normalizes document text into tokenized stream.
    - Matches terms using word-boundary regular expressions against the controlled skill taxonomy
      plus any dynamically added admin technical skills.
    - Categorizes identified skills by engineering domain.
    - NOTE: NLP extraction only identifies claimed/mentioned skills; it NEVER proves verified proficiency.
    """
    if not raw_text or not raw_text.strip():
        return {
            "skills": [],
            "categorized": {},
            "skill_categories": {},
            "count": 0,
            "engine": "Transparent Controlled-Vocabulary NLP Matcher"
        }

    text = raw_text[:100000]  # Bound regex scan size for safety

    vocab = list(ALL_SKILLS)
    cat_lookup = dict(SKILL_TO_CATEGORY)
    if extra_skills:
        seen_low = {s.lower() for s in vocab}
        for item in extra_skills:
            if isinstance(item, dict):
                sname = item.get("name", "").strip()
                scat = item.get("category", "General").strip() or "General"
            else:
                sname = str(item).strip()
                scat = "General"
            if sname and sname.lower() not in seen_low:
                vocab.append(sname)
                cat_lookup[sname.lower()] = scat
                seen_low.add(sname.lower())

    found_skills = []
    found_set = set()

    for skill in vocab:
        skill_lower = skill.lower()
        if skill_lower in found_set:
            continue

        if skill == "C":
            pattern = r"(?<![a-zA-Z0-9_])C(?![a-zA-Z0-9_+#])"
            if re.search(pattern, text):
                found_skills.append(skill)
                found_set.add(skill_lower)
        elif skill == "C++":
            pattern = r"(?<![a-zA-Z0-9_])C\+\+(?![a-zA-Z0-9_])"
            if re.search(pattern, text, re.IGNORECASE):
                found_skills.append(skill)
                found_set.add(skill_lower)
        elif skill == "C#":
            pattern = r"(?<![a-zA-Z0-9_])C#(?![a-zA-Z0-9_])"
            if re.search(pattern, text, re.IGNORECASE):
                found_skills.append(skill)
                found_set.add(skill_lower)
        elif skill == "R":
            pattern = r"(?<![a-zA-Z0-9_])R(?![a-zA-Z0-9_+#])"
            if re.search(pattern, text):
                found_skills.append(skill)
                found_set.add(skill_lower)
        elif skill == "Go":
            pattern = r"(?<![a-zA-Z0-9_])(?:Golang|Go language|Go programming)(?![a-zA-Z0-9_])"
            if re.search(pattern, text, re.IGNORECASE):
                found_skills.append(skill)
                found_set.add(skill_lower)
        else:
            escaped = re.escape(skill_lower)
            pattern = rf"(?<![a-zA-Z0-9_]){escaped}(?![a-zA-Z0-9_])"
            if re.search(pattern, text, re.IGNORECASE):
                found_skills.append(skill)
                found_set.add(skill_lower)

    found_skills = sorted(found_skills)

    categorized = {}
    skill_categories = {}
    for s in found_skills:
        cat = cat_lookup.get(s.lower(), "Other")
        skill_categories[s] = cat
        if cat not in categorized:
            categorized[cat] = []
        categorized[cat].append(s)

    return {
        "skills": found_skills,
        "categorized": categorized,
        "skill_categories": skill_categories,
        "count": len(found_skills),
        "engine": "Transparent Controlled-Vocabulary NLP Matcher"
    }
