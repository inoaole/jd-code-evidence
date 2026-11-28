"""Retrieval eval for the Code RAG chatbot.

Indexes this repository at a fixed commit with the app's own pipeline
(select_source_candidates -> build_code_documents -> PortfolioVectorStore with
Upstage embeddings), runs every question in eval/questions.jsonl through
vector_store.search(k=6), and scores retrieval at several relevance thresholds.

Run from the repo root with UPSTAGE_API_KEY in .env:
    uv run --extra dev python -m eval.run_eval
"""

import json
import subprocess
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS_COMMIT = "b045021"  # solution branch before eval/ existed: questions never index themselves
K = 6
THRESHOLDS = [round(0.20 + 0.05 * i, 2) for i in range(7)]  # 0.20 .. 0.50
APP_THRESHOLD = 0.35


def load_questions(path: Path = ROOT / "eval" / "questions.jsonl") -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _line_hit(question: dict, hit: dict) -> bool:
    return (
        hit["path"] == question["gold_path"]
        and hit["start_line"] <= question["gold_end"]
        and hit["end_line"] >= question["gold_start"]
    )


def score(questions: list[dict], retrievals: dict[str, list[dict]]) -> dict:
    """retrievals: question id -> top-K hits [{path, start_line, end_line, relevance}], best first."""
    answerable = [q for q in questions if q["answerable"]]
    unanswerable = [q for q in questions if not q["answerable"]]
    file_hits = [
        q["id"] for q in answerable if any(h["path"] == q["gold_path"] for h in retrievals[q["id"]])
    ]
    line_hits = [q["id"] for q in answerable if any(_line_hit(q, h) for h in retrievals[q["id"]])]
    sweep = []
    for t in THRESHOLDS:
        kept = {qid: [h for h in hits if h["relevance"] >= t] for qid, hits in retrievals.items()}
        sweep.append(
            {
                "threshold": t,
                "answerable_hit": sum(
                    any(_line_hit(q, h) for h in kept[q["id"]]) for q in answerable
                ),
                "answerable_refused": sum(not kept[q["id"]] for q in answerable),
                "unanswerable_refused": sum(not kept[q["id"]] for q in unanswerable),
            }
        )
    return {
        "answerable": len(answerable),
        "unanswerable": len(unanswerable),
        "file_recall_at_k": len(file_hits),
        "line_hit_at_k": len(line_hits),
        "file_misses": [q["id"] for q in answerable if q["id"] not in file_hits],
        "line_misses": [q["id"] for q in answerable if q["id"] not in line_hits],
        "sweep": sweep,
    }


def _corpus():
    from portfolio.domain import SourceCandidate, SourceFile, SourceLimits
    from portfolio.services.code_documents import build_code_documents
    from portfolio.services.source_policy import select_source_candidates

    def git(*args: str) -> bytes:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True).stdout

    commit = git("rev-parse", CORPUS_COMMIT).decode().strip()
    candidates = []
    for row in git("ls-tree", "-r", "-l", commit).decode().splitlines():
        meta, path = row.split("\t", 1)
        _, kind, sha, size = meta.split()
        if kind == "blob":
            candidates.append(SourceCandidate(path=path, sha=sha, size=int(size)))
    limits = SourceLimits()
    selection = select_source_candidates(
        candidates,
        max_files=limits.max_files,
        max_total_bytes=limits.max_total_bytes,
        max_file_bytes=limits.max_file_bytes,
    )
    files = []
    # same filters as GitHubClient._decode_blob: no NUL bytes, UTF-8 only
    for item in selection.selected:
        raw = git("show", f"{commit}:{item.path}")
        if b"\x00" in raw:
            continue
        try:
            files.append(SourceFile(path=item.path, sha=item.sha, content=raw.decode("utf-8-sig")))
        except UnicodeDecodeError:
            continue
    return commit, files, limits, build_code_documents


def index_corpus(settings):
    """Index the repo at CORPUS_COMMIT into a fresh eval store; return (store, run metadata)."""
    from langchain_upstage import UpstageEmbeddings

    from portfolio.domain import ActiveRepository, RepositoryInfo, RepositoryRef
    from portfolio.services.vector_store import PortfolioVectorStore

    commit, files, limits, build_code_documents = _corpus()
    info = RepositoryInfo(
        ref=RepositoryRef(
            owner="inoaole",
            name="pirogramming-portfolio-rag-workshop",
            full_name="inoaole/pirogramming-portfolio-rag-workshop",
            html_url="https://github.com/inoaole/pirogramming-portfolio-rag-workshop",
        ),
        default_branch="main",
        private=False,
    )
    documents, excluded = build_code_documents(info, commit, files, max_chunks=limits.max_chunks)
    store = PortfolioVectorStore(
        ROOT / ".workshop" / "eval-chroma",
        UpstageEmbeddings(
            api_key=settings.upstage_api_key.get_secret_value(),
            model=settings.upstage_embedding_model,
        ),
    )
    store.reset_and_index(
        documents,
        ActiveRepository(
            repository=info.ref.full_name,
            commit_sha=commit,
            default_branch=info.default_branch,
            private=False,
            indexed_files=len({d.metadata["source_path"] for d in documents}),
            indexed_chunks=len(documents),
        ),
    )
    return store, {
        "corpus_commit": commit,
        "files": len(files),
        "chunks": len(documents),
        "chunks_excluded_files": len(excluded),
    }


def retrieve_all(store, questions: list[dict]) -> dict[str, list[dict]]:
    """Top-K hits per question id, best first, with no relevance cutoff."""
    retrievals = {}
    for q in questions:
        # -inf keeps the true top K; RetrievedChunk clamps relevance to [0, 1]
        chunks = store.search(q["question"], k=K, min_relevance=float("-inf"))
        retrievals[q["id"]] = [
            {
                "path": c.metadata["source_path"],
                "start_line": int(c.metadata["start_line"]),
                "end_line": int(c.metadata["end_line"]),
                "relevance": round(c.relevance, 4),
            }
            for c in chunks
        ]
    return retrievals


def write_report(run: dict) -> str:
    """Write eval/results.json and eval/results.md; return the Markdown report."""
    (ROOT / "eval" / "results.json").write_text(
        json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report = _report(run)
    (ROOT / "eval" / "results.md").write_text(report, encoding="utf-8")
    return report


def main() -> None:
    from portfolio.runtime import WorkshopSettings

    settings = WorkshopSettings(_env_file=ROOT / ".env")
    if settings.upstage_api_key is None:
        raise SystemExit("UPSTAGE_API_KEY is empty in .env")
    store, corpus = index_corpus(settings)
    questions = load_questions()
    retrievals = retrieve_all(store, questions)
    run = {
        "date": date.today().isoformat(),
        "corpus_commit": corpus["corpus_commit"],
        "embedding_model": settings.upstage_embedding_model,
        "files": corpus["files"],
        "chunks": corpus["chunks"],
        "chunks_excluded_files": corpus["chunks_excluded_files"],
        "k": K,
        **score(questions, retrievals),
        "retrievals": retrievals,
    }
    print(write_report(run))


def _report(run: dict) -> str:
    a, u = run["answerable"], run["unanswerable"]
    rows = "\n".join(
        f"| {s['threshold']:.2f}{' (app)' if s['threshold'] == APP_THRESHOLD else ''} "
        f"| {s['answerable_hit']}/{a} | {s['answerable_refused']}/{a} | {s['unanswerable_refused']}/{u} |"
        for s in run["sweep"]
    )
    return f"""# Retrieval eval

Run {run["date"]} on this repository at commit `{run["corpus_commit"][:7]}` ({run["files"]} files, {run["chunks"]} chunks), embeddings `{run["embedding_model"]}`, top {run["k"]}.
Questions and gold labels (file + line range) were written with Claude Code and checked against the files at that commit: {a} answerable, {u} about things the repo does not contain. Retrieval only; no answers are generated or judged.

- Gold file in the top {run["k"]}: {run["file_recall_at_k"]}/{a}
- A top-{run["k"]} chunk overlaps the gold lines: {run["line_hit_at_k"]}/{a}

| threshold | answerable: gold lines kept | answerable: refused | unanswerable: refused |
|---|---|---|---|
{rows}

Misses (gold file not in top {run["k"]}): {", ".join(run["file_misses"]) or "none"}
Misses (gold lines not in top {run["k"]}): {", ".join(run["line_misses"]) or "none"}

Per-question retrievals: `eval/results.json`. Rerun: `uv run --extra dev python -m eval.run_eval`.
"""


if __name__ == "__main__":
    main()
