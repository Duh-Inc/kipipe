"""Finding the application circuit in a datasheet (HANDOFF problem 2). Docling items written by hand."""
from kipipe import docparse as dp


def item(kind, label, text, page, box=None):
    return {"kind": kind, "label": label, "text": text, "page": page, "index": 0,
            "bbox": None if box is None else {"l": box[0], "b": box[1], "r": box[2], "t": box[3], "coord_origin": "BOTTOMLEFT"}}


def test_caption_still_wins():
    its = [item("picture", "picture", "", 3, (50, 300, 550, 700)),
           item("text", "caption", "Figure 12. Typical Application Circuit", 3)]
    f = dp.figure({}, its)
    assert f["page"] == 3 and f["found_by"] == "caption"


def test_ti_style_heading_with_a_descriptive_caption():
    its = [item("picture", "picture", "", 14, (50, 500, 300, 700)),        # a graph above the section: not it
           item("text", "section_header", "8.2 Typical Application", 14),
           item("text", "text", "The device is used as a 5-V to 3.3-V regulator.", 14),
           item("picture", "picture", "", 15, (60, 400, 560, 720)),
           item("text", "caption", "Figure 8-1. 5-V to 3.3-V Regulator", 15)]
    f = dp.figure({}, its)
    assert f["found_by"] == "heading" and f["page"] == 15 and f["caption"].startswith("Figure 8-1")
    assert f["bbox"]["l"] == 60


def test_other_wordings_and_a_clear_miss():
    for words in ("Typical Connection Diagram", "Reference Schematic", "Application Example", "Basic Application"):
        its = [item("picture", "picture", "", 2, (10, 10, 400, 400)), item("text", "caption", words, 2)]
        assert dp.figure({}, its), words
    its = [item("text", "section_header", "Pin Configuration", 1), item("text", "caption", "Figure 1. Block Diagram", 2)]
    assert dp.figure({}, its) is None
    assert dp.figure_misses(its) == ["Pin Configuration", "Figure 1. Block Diagram"]
