from portfolio.services.rag import _citations
from tests.rag_cases import chunk


def test_citations_use_retrieved_metadata_and_preserve_relevance():
    retrieved = chunk()

    citations = _citations([retrieved])

    assert len(citations) == 1
    assert citations[0].repository == "owner/repo"
    assert citations[0].source_path == "src/app.py"
    assert citations[0].source_url.endswith("/src/app.py#L18-L46")
    assert citations[0].relevance == 0.95


def test_citations_skip_missing_urls_and_deduplicate_by_source_url():
    first = chunk()
    duplicate = chunk()
    duplicate.metadata["repository"] = "untrusted-duplicate"
    duplicate.relevance = 0.5
    missing = chunk(source_path="src/missing.py")
    missing.metadata["source_url"] = ""

    citations = _citations([first, duplicate, missing])

    assert len(citations) == 1
    assert citations[0].repository == "owner/repo"
    assert citations[0].relevance == 0.95
