"""Optional OCR with PaddleOCR. read_text() returns None when no engine is installed, so the
rest of AI-EVE keeps working (it then only checks screenshot reuse).

The text is used to compute features and is never stored.
Install:  pip install paddlepaddle paddleocr   (Python 3.12; models download on first use)
"""

import io

_engine = None
_tried = False


def _load():
    """Create the PaddleOCR engine once. Option names differ between PaddleOCR versions."""
    global _engine, _tried
    if _tried:
        return _engine
    _tried = True
    try:
        from paddleocr import PaddleOCR
    except Exception:                           # not installed, or its backend failed to import
        return None
    for options in (
        {"lang": "en", "use_doc_orientation_classify": False,
         "use_doc_unwarping": False, "use_textline_orientation": False},     # PaddleOCR 3.x
        {"lang": "en"},                                                       # older versions
    ):
        try:
            _engine = PaddleOCR(**options)
            return _engine
        except Exception:
            continue
    return None


def _extract_texts(results) -> list:
    """Pull the recognised strings out of PaddleOCR's output, whichever version produced it."""
    texts = []
    for item in results or []:
        if isinstance(item, dict) or hasattr(item, "keys"):          # 3.x: result objects behave like dicts
            try:
                texts.extend(str(t) for t in item["rec_texts"])
                continue
            except (KeyError, TypeError):
                pass
        if isinstance(item, (list, tuple)):                           # 2.x: [[box, (text, score)], ...] per page
            for line in item or []:
                try:
                    texts.append(str(line[1][0]))
                except (IndexError, TypeError, KeyError):
                    continue
    return texts


def read_text(data: bytes):
    """Text found on screen as one string, or None if OCR is unavailable or fails."""
    engine = _load()
    if engine is None:
        return None
    try:
        import numpy as np
        from PIL import Image

        rgb = Image.open(io.BytesIO(data)).convert("RGB")
        array = np.array(rgb)[:, :, ::-1]                             # PaddleOCR expects BGR
        results = engine.predict(array) if hasattr(engine, "predict") else engine.ocr(array, cls=True)
        return " ".join(_extract_texts(results))
    except Exception:
        return None