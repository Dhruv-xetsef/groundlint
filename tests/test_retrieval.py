from groundlint.models import Page, SourceDoc
from groundlint.retrieval import Retriever, chunk_document


def test_chunks_keep_pages_and_the_relevant_one_ranks_first() -> None:
    filler = " ".join(f"Filler sentence number {n} about weather." for n in range(80))
    document = SourceDoc(
        "d.pdf", "pdf", [Page(filler, 1), Page("The warehouse robot lifts 40 kg.", 2)]
    )
    chunks = chunk_document(document, size=300)
    assert all(len(chunk.text) <= 360 for chunk in chunks)
    assert {chunk.page for chunk in chunks} == {1, 2}
    retriever = Retriever(chunks)
    assert retriever.search("How much can the robot lift? 40 kg", 2)[0].page == 2
    assert len(retriever.search("zzz qqq", 3)) == 3  # nothing matches: opening passages


def test_text_without_punctuation_is_still_cut() -> None:
    document = SourceDoc("t", "text", [Page("word " * 1000)])
    assert max(len(c.text) for c in chunk_document(document, size=200)) <= 200
