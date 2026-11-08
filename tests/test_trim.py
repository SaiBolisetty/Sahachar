"""Event payloads stay bounded without losing their shape: a big tool result keeps its keys and
loses only its longest texts, so a screen can still read the parts it shows back from the log."""
from mcp_server.registry import _trim


def test_a_small_result_is_kept_as_it_is():
    small = {"status": "ok", "answer": "₹5,000 a month", "_display": {"links": [{"title": "a", "url": "u"}]}}
    assert _trim(small) is small


def test_a_big_result_loses_its_longest_texts_first():
    big = {"status": "ok", "answer": "x" * 900, "from_the_web": True,
           "_display": {"links": [{"title": "Housing.com", "url": "https://housing.com/pg"}],
                        "searched": ["pg rent ameerpet"], "suggestions_html": "<style>" + "y" * 7000}}
    slim = _trim(big)
    assert slim["status"] == "ok" and slim["from_the_web"] is True
    assert slim["_display"]["links"] == big["_display"]["links"] and slim["_display"]["searched"] == ["pg rent ameerpet"]
    assert slim["answer"] is None and slim["_display"]["suggestions_html"] is None
    assert slim["left_out"] == ["answer (900 characters)", "_display.suggestions_html (7007 characters)"]
    assert big["answer"] == "x" * 900                                # the result the model gets is untouched


def test_only_a_result_made_of_many_small_pieces_is_cut_to_a_preview():
    many = {"rows": [{"n": i, "text": "r" * 100} for i in range(100)]}
    cut = _trim(many)
    assert cut["truncated"] is True and len(cut["preview"]) == 6000
