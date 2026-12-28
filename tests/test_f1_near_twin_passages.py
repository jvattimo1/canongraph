"""Two downloads of one file differ only by the data room's stamp on each page, so their passages
are not word for word the same and both took a place in the results (field test, 21 Dec: the same
page of the same memorandum was hits 1 and 2, and again 4 and 5)."""
from canongraph import slim

BODY = ("The operator plans to convert depots to the unattended format as existing equipment reaches the end of "
        "its life, starting with the largest city sites and moving outward over the following decade.")


def _p(doc, h, page, text):
    return {"chunk_id": f"{doc}:v1:3:{h}", "doc_id": doc, "page": page, "text": text}


def test_the_same_page_of_two_downloads_is_one_hit():
    a = _p("memo.pdf", "aaaaaaaa1", 85, BODY.replace("starting", "confidential Bo Sample samplefund.com Sep 12, 2030 9:11 AM EDT starting"))
    b = _p("copy/memo.pdf", "bbbbbbbb2", 85, "confidential Ada Example examplecapital.com Mar 03, 2031 09:15 GMT-05:00\n" + BODY)
    assert slim._one_per_text([b, _p("x/memo.pdf", "99999999a", 85, BODY + " confidential Cy Other otherco.com Dec 15, 2031 05:35 GMT-05:00")])[1]
    c = _p("other.pdf", "cccccccc3", 85, "A different passage about lease terms on the same page number of another report.")
    kept, also = slim._one_per_text([a, b, c])
    assert [p["doc_id"] for p in kept] == ["memo.pdf", "other.pdf"]
    assert also == {"aaaaaaaa": ["copy/memo.pdf"]}


def test_passages_that_merely_overlap_stay_apart():
    a = _p("memo.pdf", "aaaaaaaa1", 85, BODY)
    later = _p("memo-v2.pdf", "dddddddd4", 85, BODY.replace("the following decade", "five years").replace("largest", "smallest"))
    same_doc = _p("memo.pdf", "eeeeeeee5", 85, BODY + " More.")
    other_page = _p("copy/memo.pdf", "ffffffff6", 86, BODY)
    kept, also = slim._one_per_text([a, later, same_doc, other_page])
    assert len(kept) == 4 and also == {}
