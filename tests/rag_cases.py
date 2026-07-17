from types import SimpleNamespace

from portfolio.domain import RetrievedChunk


class RecordingModel:
    def __init__(self, answer: str = "코드 근거를 찾았습니다."):
        self.answer = answer
        self.calls = []

    def invoke(self, messages):
        self.calls.append(messages)
        return SimpleNamespace(content=self.answer)


def chunk(
    *,
    content: str = "def run():\n    return True",
    source_path: str = "src/app.py",
    start_line: int = 18,
    end_line: int = 46,
    source_url: str | None = None,
) -> RetrievedChunk:
    url = source_url or (
        f"https://github.com/owner/repo/blob/commit123/{source_path}"
        f"#L{start_line}-L{end_line}"
    )
    return RetrievedChunk(
        content=content,
        metadata={
            "repository": "owner/repo",
            "commit_sha": "commit123",
            "source_path": source_path,
            "source_url": url,
            "start_line": start_line,
            "end_line": end_line,
            "chunk_index": 0,
        },
        relevance=0.95,
    )
