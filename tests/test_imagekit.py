import io
import random

import pytest
from PIL import Image, ImageDraw

from textkit.imagekit import hamming, image_features, screenshot_features

TASK = "Add login page with JWT authentication\nUsers can sign in with email and password."


def fake_ui(seed, w=800, h=500):
    """A repeatable picture made of coloured rectangles (stands in for a screenshot)."""
    rng = random.Random(seed)
    img = Image.new("RGB", (w, h), (250, 250, 250))
    d = ImageDraw.Draw(img)
    for _ in range(25):
        x, y = rng.randint(0, w - 120), rng.randint(0, h - 60)
        d.rectangle([x, y, x + rng.randint(40, 260), y + rng.randint(20, 90)],
                    fill=tuple(rng.randint(0, 255) for _ in range(3)))
    return img


def png(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def jpeg(img, quality):
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def test_identical_resized_and_recompressed_copies_hash_almost_the_same():
    a = fake_ui(1)
    base = image_features(png(a))["dhash"]
    assert hamming(base, image_features(png(a))["dhash"]) == 0
    assert hamming(base, image_features(png(a.resize((400, 250))))["dhash"]) <= 4
    assert hamming(base, image_features(jpeg(a, 40))["dhash"]) <= 4


def test_different_pictures_hash_far_apart():
    assert hamming(image_features(png(fake_ui(1)))["dhash"], image_features(png(fake_ui(2)))["dhash"]) > 15


def test_blank_images_are_flagged_and_real_ones_are_not():
    assert image_features(png(Image.new("RGB", (400, 300), (255, 255, 255))))["blank"] is True
    assert image_features(png(fake_ui(3)))["blank"] is False


def test_unreadable_data_is_not_an_image():
    assert image_features(b"not an image at all") is None
    assert image_features(b"") is None


def test_tiny_images_are_ignored_as_icons():
    assert screenshot_features(png(Image.new("RGB", (32, 32), (10, 10, 10))), TASK) is None


def test_features_without_ocr_say_so():
    f = screenshot_features(png(fake_ui(4)), TASK, reader=None)
    assert f["ocr_available"] is False and f["ocr_words"] is None and f["vector"] is None
    assert f["task_words"] > 5 and len(f["dhash"]) == 16


def test_ocr_text_becomes_a_vector_and_is_never_kept():
    reader = lambda data: "Login Email Password Sign in Forgot password"
    f = screenshot_features(png(fake_ui(5)), TASK, reader=reader)
    assert f["ocr_available"] is True and f["ocr_words"] == 7 and f["vector"]["i"]
    assert "forgot" not in str(f).lower()


def test_ocr_that_finds_nothing_is_different_from_ocr_unavailable():
    f = screenshot_features(png(fake_ui(6)), TASK, reader=lambda data: "")
    assert f["ocr_available"] is True and f["ocr_words"] == 0 and f["vector"] is None


def test_decompression_bombs_are_refused():
    big = Image.new("L", (9000, 9000), 0)          # 81 megapixels, above the 40 MP limit
    assert image_features(png(big)) is None