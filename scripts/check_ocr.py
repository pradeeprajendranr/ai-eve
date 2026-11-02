"""Check that OCR works on this computer.

Draws an image containing known words, reads it back with the OCR engine and reports.
Usage:  python scripts/check_ocr.py
"""

import io
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image, ImageDraw, ImageFont

from textkit.ocr import read_text

EXPECTED = ("login", "email", "password", "sign")


def main() -> int:
    img = Image.new("RGB", (900, 260), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=48)
    draw.text((30, 30), "Login   Email   Password", fill="black", font=font)
    draw.text((30, 140), "Sign in   Forgot password", fill="black", font=font)
    buffer = io.BytesIO()
    img.save(buffer, "PNG")

    print("Reading the test image (the first run downloads the OCR models, which can take a while)...")
    text = read_text(buffer.getvalue())
    if text is None:
        print("OCR is NOT available. Install it with:  pip install paddlepaddle paddleocr")
        print("Until then AI-EVE still checks screenshot reuse, but cannot read what is on screen.")
        return 1
    found = [word for word in EXPECTED if word in text.lower()]
    print(f"OCR read: {text!r}")
    print(f"{len(found)} of {len(EXPECTED)} expected words found.")
    return 0 if len(found) >= 3 else 1


if __name__ == "__main__":
    sys.exit(main())