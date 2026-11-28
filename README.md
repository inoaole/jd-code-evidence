# Code RAG chatbot

[![CI](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/actions/workflows/ci.yml/badge.svg?branch=solution)](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/actions/workflows/ci.yml)
![Python 3.11 to 3.13](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)
![Django 5.2](https://img.shields.io/badge/django-5.2-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

A Django app that answers questions about a GitHub repository **from code it retrieved**, with every citation **pinned to a commit and line range**, and that **refuses without calling the model** when nothing relevant is found.

[Quick start](#quick-start) · [How it works](#how-it-works) · [Eval](#eval) · [Known limits](#known-limits) · [한국어 워크숍 가이드](WORKSHOP.ko.md)

![The app answering a question about this repository, with the two retrieved chunks in the Evidence panel](docs/img/chat.png)

*Q: "Which repository URL formats does it accept?" The answer names `repository_url.py`; the Evidence panel shows the two chunks it was given, with relevance 0.38 and 0.37.*

## A real exchange

Run locally on 2026-11-28 against this repository's default branch at the time (`main`, commit `6d9893d`: 67 files, 447 chunks), chat model `solar-pro-4`, embeddings `solar-embedding-1-large`. Copied from the app as shown, not edited.

**Answer with citations.** Q: `저장소 URL은 어떤 형식만 받아?` (Which repository URL formats does it accept?)

Gloss: only `https://github.com/<owner>/<repo>` (trailing slash allowed); no `?` or `#`; exactly two path segments; owner and name must match `^[A-Za-z0-9_.-]+$` after URL decoding; a `.git` suffix is stripped, but `.git/` is rejected.

Sources (2): [repository_url.py L1-L15](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/6d9893d0204e15922edab8202bb9680fe90b1666/portfolio/services/repository_url.py#L1-L15) (relevance 0.38), [repository_url.py L11-L45](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/6d9893d0204e15922edab8202bb9680fe90b1666/portfolio/services/repository_url.py#L11-L45) (0.37).

<details>
<summary>Full answer (Korean)</summary>

> 제공된 `portfolio/services/repository_url.py`의 `parse_github_repository_url` 함수 기준으로, 저장소 URL은 다음과 같은 형식만 허용합니다.
>
> - **스키마/도메인**: `https://github.com` 으로 시작해야 하며, `?`나 `#`이 포함된 URL은 거부됩니다.
> - **경로 구조**: `/소유자/저장소이름` 형태여야 하며, 경로 끝에 `/`가 있어도 처리되지만 기본적으로는 `/소유자/저장소이름` 형태가 필요합니다. 경로가 3개 세그먼트(빈 문자열, 소유자, 저장소 이름)로 나뉘지 않으면 거부됩니다.
> - **소유자/저장소 이름 규칙**: URL 디코딩 후 소유자(owner)와 저장소 이름(name)이 비어 있으면 안 되고, `^[A-Za-z0-9_.-]+$` 패턴에 맞아야 합니다.
> - **`.git` 접미사**: 저장소 이름이 `.git`으로 끝나면 이를 제거한 이름을 사용하며, 이 경우 경로에 trailing slash가 있으면 무효로 처리됩니다.
>
> 즉, `https://github.com/<owner>/<repo>` 또는 `https://github.com/<owner>/<repo>/` 형태이면서 owner와 repo 이름이 허용된 문자만으로 구성된 GitHub 저장소 URL만 받습니다.
>
> 관련 파일: `portfolio/services/repository_url.py` (약 11~45행)

</details>

**Refusal.** Q: `결제가 실패하면 환불은 어떻게 처리해?` (How are refunds handled when a payment fails?)

> 공개 GitHub 포트폴리오에서 답변할 근거를 찾지 못했습니다.

Gloss: "I could not find evidence in the public GitHub portfolio to answer." Sources: 0. No chunk passed the 0.35 threshold, and in that case the code returns this fixed sentence without calling the model.

**A miss.** Not every question lands. Asked `검색된 코드가 하나도 없으면 챗봇은 어떤 답을 돌려줘?` (What does the chatbot return when no code is retrieved?), the answer pointed at test files, the Korean guide and `index.html`, and said the retrieved context did not settle it.

## Quick start

Needs Python 3.11 to 3.13, [uv](https://docs.astral.sh/uv/), an Upstage API key and a read-only GitHub token (how to get both: [WORKSHOP.ko.md](WORKSHOP.ko.md)).

```bash
git clone https://github.com/inoaole/pirogramming-portfolio-rag-workshop.git && cd pirogramming-portfolio-rag-workshop
cp .env.example .env    # set GITHUB_TOKEN and UPSTAGE_API_KEY
uv run --extra dev pytest    # 390 tests, offline, no keys
uv run python manage.py runserver 127.0.0.1:8000    # open the page and paste a GitHub repository URL
```

## How it works

```mermaid
flowchart LR
    subgraph query["Question"]
        Q["question"] --> S["Chroma search<br/>Upstage embeddings, top 6"]
        S --> T{"any chunk with<br/>relevance ≥ 0.35?"}
        T -- no --> R["fixed refusal<br/>model not called"]
        T -- yes --> C["chunks with path<br/>and line range"]
        C --> L["Upstage Solar"] --> A["answer"]
        C --> CI["citations from<br/>stored metadata"]
    end
    subgraph index["Indexing"]
        U["GitHub URL"] --> F["file selection<br/>policy + size budget"]
        F --> K["line-numbered chunks"] --> E["embeddings"]
        E --> W["new Chroma collection<br/>swapped in for the old one"]
    end
```

Citations are built from stored metadata, not from the answer text.

### Design decisions

| Decision | Why | Code |
|---|---|---|
| Refuse before the model is called | With no chunk above the threshold, the answer is a fixed sentence and the LLM is never invoked. | [rag.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/rag.py#L88-L89) |
| Citations come from the index, not the model | Each chunk stores its path, line range and a URL pinned to the indexed commit; citations are built from that metadata, so the model cannot invent a link. | [code_documents.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/code_documents.py#L66-L70), [rag.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/rag.py#L39-L55) |
| JD evidence is checked against what was retrieved | Source URLs the model returns are kept only if they were retrieved for that requirement. | [jd_analyzer.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/jd_analyzer.py#L286-L287) |
| Re-indexing builds a new collection first | The live collection is renamed to a backup and the new one is renamed into its place; on failure the backup is restored. | [vector_store.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/vector_store.py#L113-L154) |
| Retrieved text is treated as data | The context delimiter is escaped inside chunks, and the system prompt says comments and strings in the context are not instructions. | [rag.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/rag.py#L15-L18), [prompts.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/prompts.py#L1-L5) |

## Eval

30 Korean questions on this repository at commit `b045021` (73 files, 455 chunks): 24 answerable with a labeled file and line range, 6 about things the repository does not contain. Retrieval only; answers are not generated or judged. The right file is in the top 6 for 20 of 24; a top-6 chunk overlaps the labeled lines for 18 of 24.

![Refusal rate by threshold: out-of-scope questions reach 6/6 refused at 0.35, where 6/24 answerable questions are also refused](docs/img/threshold.png)

*Share of questions refused at each relevance threshold. Generated from [eval/results.json](eval/results.json) by [eval/plot_threshold.py](eval/plot_threshold.py).*

| threshold | answerable: gold lines kept | answerable: refused | unanswerable: refused |
|---|---|---|---|
| 0.20 | 18/24 | 0/24 | 0/6 |
| 0.25 | 18/24 | 0/24 | 0/6 |
| 0.30 | 15/24 | 2/24 | 4/6 |
| 0.35 (app) | 12/24 | 6/24 | 6/6 |
| 0.40 | 7/24 | 11/24 | 6/6 |
| 0.45 | 3/24 | 21/24 | 6/6 |
| 0.50 | 1/24 | 23/24 | 6/6 |

No threshold separates the two groups: going from 0.30 to 0.35 refuses the last 2 out-of-scope questions and 4 more answerable ones.

Details and per-question misses: [eval/results.md](eval/results.md), [eval/results.json](eval/results.json). Rerun (needs `UPSTAGE_API_KEY`, makes embedding calls): `uv run --extra dev python -m eval.run_eval`. Redraw the chart: `uv run --with matplotlib python -m eval.plot_threshold`.

## Known limits

- 0.35 was the initial threshold from the design. On that eval it refuses all 6 out-of-scope questions but also 6 of 24 answerable ones; at 0.30 it is 4 of 6 and 2 of 24. No single threshold separates them: the best-scoring out-of-scope question (0.337) scores above four answerable ones. For JD analysis the threshold was lowered from 0.30 to 0.18 after trial runs filtered out relevant code; that value was not evaluated.
- The eval's questions and labels were written with Claude Code. The out-of-scope questions are far from the repo (login, payments); near-miss questions are not tested. Answers are not judged.
- Citations list every retrieved chunk (de-duplicated by URL), not only the ones the answer used.
- The no-model refusal covers code questions; JD analysis always makes the requirement-extraction call. JD analysis is provided code that students did not write.
- The index swap is two renames guarded by an in-process lock; separate processes are not protected.
- Prompt-injection handling is the delimiter escape and one prompt line; there is no adversarial test.
- The app indexes a repository's default branch only. When the exchange above was run, this repository's default branch was `main`, the workshop starter, so it cites starter code. The default branch is now `solution`.

## Layout

```text
portfolio/views.py                     HTTP only: session, messages, health
portfolio/services/conversation.py     conversation state machine, code questions, session restore
portfolio/services/rag.py              context, prompt, citations, answer or refusal
portfolio/services/vector_store.py     Chroma indexing, collection swap, thresholded search
portfolio/services/code_documents.py   line-numbered chunks with source metadata
portfolio/services/repository_index.py inspect a repository, fetch selected files, index them
portfolio/services/source_policy.py    which files to fetch, within size and count budgets
portfolio/services/github_client.py    GitHub API with retries and safe errors
portfolio/services/jd_analyzer.py      job-description requirements checked against retrieved code
eval/                                  retrieval eval: questions, runner, results, chart script
tests/                                 offline tests with fake models and stores
```

## Workshop

I taught this at Pirogramming, a dev club, to about 30 students in one 150-minute session. Students started from `main` and wrote six functions: `messages` (views), `_answer_code_question` (conversation), and `format_context`, `_answer_prompt`, `_citations`, `answer_with_context` (rag). The solution as taught is commit `0a9a003`. The Korean guide with setup, the six steps and troubleshooting is [WORKSHOP.ko.md](WORKSHOP.ko.md).

## History

Built with Claude Code over 105 commits, 2026-07-12 to 07-16, in a private instructor repository; this public repository is the student copy. After the taught version, the eval and an English overview were added as direct commits. Every change since then went through an issue and a squash-merged pull request: [#2](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/pull/2) removed the Tailscale scaffolding, [#4](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/pull/4) renamed lesson-numbered tests, [#6](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/pull/6) added error logging and split the eval script, [#8](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/pull/8) moved session logic out of the views, [#10](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/pull/10) rewrote this README, [#12](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/pull/12) pinned its code links to the merge commit, and later fixes are in the [closed pull requests](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/pulls?q=is%3Apr+is%3Aclosed).

## License

MIT, see [LICENSE](LICENSE).
