"""Privacy-preserving features for screenshots.

The image and any text read from it are used only to compute these features and are then
discarded. Stored: file hash, size, a perceptual hash (to spot the same screenshot reused
or lightly re-saved), a blank-image flag, and, when OCR is available, a word count and a
hashed topic vector of the text on screen (never the text itself).
"""

import hashlib
import io

from PIL import Image, ImageStat, UnidentifiedImageError

from textkit.features import hashed_vector, task_features, tokenize

Image.MAX_IMAGE_PIXELS = 40_000_000       # refuse decompression bombs
MIN_WIDTH, MIN_HEIGHT = 100, 60           # smaller images are icons or badges, not screenshots


def image_features(data: bytes):
    """Hash, size, perceptual hash and blank flag of an image, or None if it is not a
    readable image."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None
    width, height = img.size
    gray = img.convert("L")                    # animated images: first frame only
    small = gray.resize((9, 8), Image.Resampling.LANCZOS)
    px = list(small.tobytes())            # 72 grey values, one byte each
    bits = 0
    for row in range(8):                       # difference hash: is each pixel brighter than its neighbour?
        for col in range(8):
            bits = (bits << 1) | (1 if px[row * 9 + col] > px[row * 9 + col + 1] else 0)
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "width": width,
        "height": height,
        "dhash": f"{bits:016x}",
        "blank": ImageStat.Stat(gray).stddev[0] < 4.0,   # near-uniform image: nothing to see
    }


def hamming(hash_a: str, hash_b: str) -> int:
    """Number of differing bits between two perceptual hashes (0 = identical picture)."""
    return bin(int(hash_a, 16) ^ int(hash_b, 16)).count("1")


def screenshot_features(data: bytes, task_text: str, reader=None):
    """All features for one screenshot, or None if it is unreadable or too small.

    `reader(data)` returns the text on screen, or None when no OCR engine is available."""
    feats = image_features(data)
    if feats is None or feats["width"] < MIN_WIDTH or feats["height"] < MIN_HEIGHT:
        return None
    text = reader(data) if reader else None
    tokens = tokenize(text) if text is not None else []
    return {
        **feats,
        "ocr_available": text is not None,
        "ocr_words": len(tokens) if text is not None else None,
        "vector": hashed_vector(tokens) if tokens else None,
        **task_features(task_text),
    }