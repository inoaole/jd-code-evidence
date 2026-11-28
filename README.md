# Code RAG chatbot

[![CI](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/actions/workflows/ci.yml/badge.svg?branch=solution)](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/actions/workflows/ci.yml)
![Python 3.13 in CI](https://img.shields.io/badge/python-3.13-blue)
![Django 5.2](https://img.shields.io/badge/django-5.2-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

A Django app that answers questions about a GitHub repository **from code it retrieved**, with every citation **pinned to a commit and line range**, and that **refuses without calling the LLM** when nothing relevant is found (the question is still embedded).

[Quick start](#quick-start) · [How it works](#how-it-works) · [Eval](#eval) · [Known limits](#known-limits) · [한국어 워크숍 가이드](WORKSHOP.ko.md)

![The app answering a question about this repository, with the two retrieved chunks in the Evidence panel](docs/img/chat.png)

*Q: "Which repository URL formats does it accept?" The answer names `repository_url.py`; the Evidence panel shows the two chunks it was given, with relevance 0.38 and 0.37. Run locally on 2026-11-28 with `solar-pro-4` and `solar-embedding-1-large`, indexing commit `6d9893d` (the starter `main`, then the default branch: 67 files, 447 chunks); `repository_url.py` is identical on `solution`.*

## Quick start

Needs Python 3.11 to 3.13, [uv](https://docs.astral.sh/uv/), an Upstage API key and a read-only GitHub token (how to get both: [WORKSHOP.ko.md](WORKSHOP.ko.md)).

```bash
git clone https://github.com/inoaole/pirogramming-portfolio-rag-workshop.git
cd pirogramming-portfolio-rag-workshop
cp .env.example .env          # set GITHUB_TOKEN and UPSTAGE_API_KEY
uv run --extra dev pytest     # 390 tests, offline, no keys
uv run python manage.py runserver 127.0.0.1:8000
```

Open http://127.0.0.1:8000 and paste a GitHub repository URL.

## How it works

```mermaid
flowchart LR
    Q[question] --> S[Chroma top 6]
    S --> T{relevance >= 0.35?}
    T -- no --> R[fixed refusal]
    T -- yes --> L[Upstage Solar]
    L --> A[answer]
    S --> C[citations from metadata]
```

The question is embedded and searched in Chroma. If no chunk reaches 0.35, the app returns a fixed sentence and the LLM is not called: the out-of-scope question `결제가 실패하면 환불은 어떻게 처리해?` (How are refunds handled when a payment fails?) returned `공개 GitHub 포트폴리오에서 답변할 근거를 찾지 못했습니다.` ("I could not find evidence in the public GitHub portfolio to answer.") with 0 sources. Otherwise the chunks, with path and line range, go to Upstage Solar, and citations are built from stored metadata, not from the answer text.

Indexing fetches the files a policy selects within a size budget, splits them into line-numbered chunks, embeds them, and swaps a new Chroma collection in for the old one.

### Design decisions

| Decision | Why | Code |
|---|---|---|
| Refuse before the model is called | With no chunk above the threshold, the answer is a fixed sentence and the LLM is never invoked. | [rag.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/rag.py#L88-L89) |
| Citations come from the index, not the model | Each chunk stores its path, line range and a URL pinned to the indexed commit; citations are built from that metadata, so the model cannot invent a link. File and line numbers written inside the answer text are not checked. | [code_documents.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/code_documents.py#L66-L70), [rag.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/rag.py#L39-L55) |
| JD evidence is checked against what was retrieved | Source URLs the model returns are kept only if they were retrieved for that requirement. | [jd_analyzer.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/jd_analyzer.py#L286-L287) |
| Re-indexing builds a new collection first | The live collection is renamed to a backup and the new one is renamed into its place; on failure the backup is restored. | [vector_store.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/vector_store.py#L113-L154) |
| Retrieved text is treated as data | The context delimiter is escaped inside chunks, and the system prompt says comments and strings in the context are not instructions. | [rag.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/rag.py#L15-L18), [prompts.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/prompts.py#L1-L5) |

## Eval

30 Korean questions on this repository at commit `b045021` (73 files, 455 chunks): 24 answerable with a labeled file and line range, 6 about things the repository does not contain. Retrieval only; answers are not generated or judged. The right file is in the top 6 for 20 of 24; a top-6 chunk overlaps the labeled lines for 18 of 24.

![Refusal rate by threshold: out-of-scope questions reach 6/6 refused at 0.35, where 6/24 answerable questions are also refused](docs/img/threshold.png)

*Share of questions refused at each relevance threshold. Generated from [eval/results.json](eval/results.json) by [eval/plot_threshold.py](eval/plot_threshold.py).*

At the app's threshold of 0.35, the initial value from the design, all 6 out-of-scope questions are refused, and so are 6 of 24 answerable ones; at 0.30 it is 4 of 6 and 2 of 24. No threshold separates the two groups: the best-scoring out-of-scope question (0.337) scores above four answerable ones.

Per-threshold table and per-question misses: [eval/results.md](eval/results.md), [eval/results.json](eval/results.json). Rerun (needs `UPSTAGE_API_KEY`, makes embedding calls): `uv run --extra dev python -m eval.run_eval`. Redraw the chart: `uv run --with matplotlib python -m eval.plot_threshold`.

## Known limits

- 0.35 trades answerable questions for refusals (see [Eval](#eval)). For JD analysis the threshold was lowered from 0.30 to 0.18 after trial runs filtered out relevant code; that value was not evaluated.
- The eval's questions and labels were written with Claude Code. The out-of-scope questions are far from the repo (login, payments); near-miss questions are not tested. Answers are not judged.
- Citations list every retrieved chunk (de-duplicated by URL), not only the ones the answer used.
- The no-model refusal covers code questions; JD analysis always makes the requirement-extraction call. JD analysis is provided code that students did not write.
- The index swap is two renames guarded by an in-process lock; separate processes are not protected.
- Prompt-injection handling is the delimiter escape and one prompt line; there is no adversarial test.
- The app indexes a repository's default branch only.
- Not every question lands. Asked `검색된 코드가 하나도 없으면 챗봇은 어떤 답을 돌려줘?` (What does the chatbot return when no code is retrieved?), the answer pointed at test files, the Korean guide and `index.html`, and said the retrieved context did not settle it.

## Layout

```text
portfolio/views.py                      HTTP: session, messages, health
portfolio/services/conversation.py      conversation state, code questions
portfolio/services/rag.py               context, prompt, citations, refusal
portfolio/services/vector_store.py      Chroma index, swap, thresholded search
portfolio/services/code_documents.py    line-numbered chunks with metadata
portfolio/services/repository_index.py  inspect, fetch and index a repository
portfolio/services/source_policy.py     which files to fetch, size budgets
portfolio/services/github_client.py     GitHub API, retries, safe errors
portfolio/services/jd_analyzer.py       job requirements vs retrieved code
eval/                                   retrieval eval and chart script
tests/                                  offline tests, fake models and stores
```

## Workshop

I taught this at Pirogramming, a dev club, to about 30 students in one 150-minute session. Students started from `main` and wrote six functions: `messages` (views), `_answer_code_question` (conversation), and `format_context`, `_answer_prompt`, `_citations`, `answer_with_context` (rag). The solution as taught is commit `0a9a003`. The Korean guide with setup, the six steps and troubleshooting is [WORKSHOP.ko.md](WORKSHOP.ko.md).

## History

Built with Claude Code over 105 commits (2026-07-12 to 07-16) in a private instructor repository; this is the student copy, and changes since go through pull requests.

## License

MIT, see [LICENSE](LICENSE).
