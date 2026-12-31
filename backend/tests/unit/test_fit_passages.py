"""The document lines sent with a message to a computer that reads slowly."""
from backend.utils.reranker import fit_passages

GUIDE = ("The tank is set to 120 degrees. The vacation setting keeps it at 50. " * 6
         + "Four blinks mean the tank is too hot. Turn the gas off. " + "Keep the receipt for the warranty. " * 8)


def test_the_closest_passage_comes_first_and_the_total_is_kept():
    kept = fit_passages([{"text": "far " * 100, "similarity": 0.4}, {"text": "near " * 100, "similarity": 0.6},
                         {"text": "unscored " * 50, "similarity": None}], "anything", 800)
    assert [p["text"][:4] for p in kept] == ["near", "far "]
    assert sum(len(p["text"]) for p in kept) <= 800


def test_a_long_passage_is_cut_to_the_sentences_about_the_question():
    (kept,) = fit_passages([{"text": GUIDE, "similarity": 0.6, "source": "guide.pdf"}], "The light blinks four times, is it hot?", 200)
    assert "Four blinks mean the tank is too hot." in kept["text"]
    assert len(kept["text"]) <= 200 and kept["source"] == "guide.pdf"


def test_a_passage_with_no_sentence_end_is_still_cut():
    (kept,) = fit_passages([{"text": "word " * 400, "similarity": 0.6}], "question", 100)
    assert 0 < len(kept["text"]) <= 100


def test_passages_that_fit_are_untouched():
    passages = [{"text": "a short one.", "similarity": 0.7}, {"text": "another.", "similarity": 0.6}]
    assert fit_passages(passages, "q", 800) == passages
