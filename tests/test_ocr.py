from textkit import ocr


def test_paddleocr_3x_style_results():
    class Result(dict):
        pass

    results = [Result(rec_texts=["Login", "Email", "Password"]), Result(rec_texts=["Sign in"])]
    assert ocr._extract_texts(results) == ["Login", "Email", "Password", "Sign in"]


def test_paddleocr_2x_style_results():
    page = [[[[0, 0], [1, 0], [1, 1], [0, 1]], ("Login", 0.99)],
            [[[0, 2], [1, 2], [1, 3], [0, 3]], ("Email", 0.97)]]
    assert ocr._extract_texts([page]) == ["Login", "Email"]


def test_empty_none_and_odd_results_are_tolerated():
    assert ocr._extract_texts(None) == [] and ocr._extract_texts([]) == []
    assert ocr._extract_texts([None, [], [[None]], {"other": 1}]) == []


def test_missing_engine_means_no_text_not_an_error(monkeypatch):
    monkeypatch.setattr(ocr, "_load", lambda: None)
    assert ocr.read_text(b"anything") is None


def test_an_engine_that_crashes_means_no_text_not_an_error(monkeypatch):
    class Broken:
        def predict(self, array):
            raise RuntimeError("model failed")

    monkeypatch.setattr(ocr, "_load", lambda: Broken())
    assert ocr.read_text(b"not even an image") is None