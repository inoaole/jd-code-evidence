from collections.abc import Sequence
from pathlib import Path
from urllib.parse import quote

from langchain_core.documents import Document
from langchain_text_splitters import Language, RecursiveCharacterTextSplitter

from portfolio.domain import RepositoryInfo, SourceFile


_LANGUAGES = {
    ".py": Language.PYTHON,
    ".js": Language.JS,
    ".jsx": Language.JS,
    ".ts": Language.TS,
    ".tsx": Language.TS,
    ".java": Language.JAVA,
    ".kt": Language.KOTLIN,
    ".go": Language.GO,
    ".rs": Language.RUST,
    ".md": Language.MARKDOWN,
    ".html": Language.HTML,
}


def language_for_path(path: str) -> Language | None:
    return _LANGUAGES.get(Path(path).suffix.lower())


def _splitter(
    path: str, chunk_size: int, chunk_overlap: int
) -> RecursiveCharacterTextSplitter:
    kwargs = {
        "chunk_size": chunk_size,
        "chunk_overlap": chunk_overlap,
        "add_start_index": True,
        "keep_separator": True,
    }
    language = language_for_path(path)
    if language is not None:
        return RecursiveCharacterTextSplitter.from_language(language, **kwargs)
    return RecursiveCharacterTextSplitter(
        separators=["\n\n", "\n", " ", ""],
        **kwargs,
    )


def chunk_source_file(
    info: RepositoryInfo,
    commit_sha: str,
    source: SourceFile,
    *,
    chunk_size: int = 1_200,
    chunk_overlap: int = 150,
) -> list[Document]:
    language = language_for_path(source.path)
    language_name = language.value if language is not None else "text"
    quoted_path = quote(source.path, safe="/")
    chunks = _splitter(source.path, chunk_size, chunk_overlap).create_documents(
        [source.content]
    )

    documents = []
    for index, chunk in enumerate(chunks):
        start = int(chunk.metadata.pop("start_index"))
        start_line = source.content.count("\n", 0, start) + 1
        end_line = max(start_line, start_line + chunk.page_content.count("\n"))
        source_url = (
            f"{info.ref.html_url}/blob/{commit_sha}/{quoted_path}"
            f"#L{start_line}-L{end_line}"
        )
        documents.append(
            Document(
                page_content=chunk.page_content,
                metadata={
                    "repository": info.ref.full_name,
                    "commit_sha": commit_sha,
                    "default_branch": info.default_branch,
                    "source_type": "code",
                    "source_path": source.path,
                    "language": language_name,
                    "chunk_index": index,
                    "start_line": start_line,
                    "end_line": end_line,
                    "source_url": source_url,
                },
            )
        )
    return documents


def build_code_documents(
    info: RepositoryInfo,
    commit_sha: str,
    files: Sequence[SourceFile],
    *,
    max_chunks: int = 3_000,
    chunk_size: int = 1_200,
    chunk_overlap: int = 150,
) -> tuple[list[Document], list[SourceFile]]:
    documents = []
    excluded = []
    for index, source in enumerate(files):
        chunks = chunk_source_file(
            info,
            commit_sha,
            source,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
        if len(documents) + len(chunks) > max_chunks:
            excluded.extend(files[index:])
            break
        documents.extend(chunks)
    return documents, excluded
