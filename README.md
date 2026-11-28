# jd-code-evidence

[![CI](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/actions/workflows/ci.yml/badge.svg?branch=solution)](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/actions/workflows/ci.yml)
![Python 3.13 in CI](https://img.shields.io/badge/python-3.13-blue)
![Django 5.2](https://img.shields.io/badge/django-5.2-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Paste a GitHub repository and a job description: each requirement is marked strong, partial or none, with commit-pinned code as evidence.

[What it does](#what-it-does) · [Quick start](#quick-start) · [How it works](#how-it-works) · [Eval](#eval) · [Known limits](#known-limits) · [한국어 워크숍 가이드](WORKSHOP.ko.md)

![JD analysis of encode/httpx against a sample job description: 80/100, five requirements strong, "Has led a team of 3+ engineers" none, Evidence panel with the retrieved code](docs/img/jd.png)

*A [sample JD written for this demo](docs/demo/sample-jd.md) (six bullets, not a real posting) against `encode/httpx` at commit `e347fb5` (96 files, 957 chunks). Run locally on 2026-11-28 with `solar-pro-4` and `solar-embedding-1-large`. The full result, copied from the app without edits: [docs/demo/httpx-result.md](docs/demo/httpx-result.md). The app's UI text is Korean.*

## What it does

**JD fit.** After a repository is indexed, "JD 적합도 분석" takes a pasted job description and returns:

- up to 8 requirements, each `required` or `preferred`, marked `strong`, `partial` or `none`, with a one-line summary and links to the code chunks behind it, pinned to the indexed commit;
- a score from 0 to 100: required counts twice as much as preferred, and strong, partial and none count 1, 0.5 and 0;
- strengths, gaps, exactly 3 portfolio actions and 3 likely interview questions.

Requirements that code cannot show, such as years of experience, team size, leadership or communication, are set to `none` whatever the model says.

**Code Q&A.** The same index answers questions about the code. Every citation is pinned to a commit and line range, and when nothing relevant is retrieved the app refuses without calling the LLM (the question is still embedded): the out-of-scope question `결제가 실패하면 환불은 어떻게 처리해?` (How are refunds handled when a payment fails?) returned `공개 GitHub 포트폴리오에서 답변할 근거를 찾지 못했습니다.` ("I could not find evidence in the public GitHub portfolio to answer.") with 0 sources.

![The app answering a question about this repository, with the two retrieved chunks in the Evidence panel](docs/img/chat.png)

*Q: "Which repository URL formats does it accept?" The answer names `repository_url.py`; the Evidence panel shows the two chunks it was given, with relevance 0.38 and 0.37. Run locally on 2026-11-28 with `solar-pro-4` and `solar-embedding-1-large`, indexing commit `6d9893d` (the starter `main`, then the default branch: 67 files, 447 chunks); `repository_url.py` is identical on `solution`.*

## Quick start

Needs Python 3.11 to 3.13, [uv](https://docs.astral.sh/uv/), an Upstage API key and a read-only GitHub token (how to get both: [WORKSHOP.ko.md](WORKSHOP.ko.md)).

```bash
git clone https://github.com/inoaole/pirogramming-portfolio-rag-workshop.git
cd pirogramming-portfolio-rag-workshop
cp .env.example .env          # set GITHUB_TOKEN and UPSTAGE_API_KEY
uv run --extra dev pytest     # 392 tests, offline, no keys
uv run python manage.py runserver 127.0.0.1:8000
```

Open http://127.0.0.1:8000, paste a GitHub repository URL, then click "JD 적합도 분석" and paste a job description, or ask a question about the code.

## How it works

```mermaid
flowchart LR
    J[job description] --> X["Solar: extract up to 8 requirements"]
    X --> S["per requirement: Chroma top 3 code chunks, relevance >= 0.18"]
    S --> E["Solar: strong / partial / none + source URLs"]
    E --> V["non-code requirement -> none; keep only retrieved URLs"]
    V --> SC[weighted score]
```

One model call extracts the requirements. Each requirement is searched separately; README and documentation files are left out of these searches. A second call judges every requirement against only its own chunks. If that call does not return valid JSON after one retry, a fallback marks each requirement with retrieved code `partial` and fills the actions and questions from templates.

For a code question, the question is searched (top 6); if no chunk reaches 0.35, a fixed sentence is returned and the LLM is not called, otherwise the chunks go to Solar and citations are built from stored metadata. Indexing fetches the files a policy selects within a size budget, splits them into line-numbered chunks, embeds them, and swaps a new Chroma collection in for the old one.

### Design decisions

| Decision | Why | Code |
|---|---|---|
| JD evidence is checked against what was retrieved | Source URLs the model returns are kept only if they were retrieved for that requirement; with none left, the requirement becomes `none`. | [jd_analyzer.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/712d0c5aee1fa307ee9f1df46f1deddb82109a1f/portfolio/services/jd_analyzer.py#L289-L290) |
| Non-code requirements are forced to `none` | Experience length, team size, leadership and communication are matched by a fixed list of Korean and English patterns before the model's answer is used. | [jd_analyzer.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/712d0c5aee1fa307ee9f1df46f1deddb82109a1f/portfolio/services/jd_analyzer.py#L280-L282), [patterns](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/712d0c5aee1fa307ee9f1df46f1deddb82109a1f/portfolio/services/jd_analyzer.py#L201-L248) |
| The score is computed, not generated | Weights live in code (`required` 2, `preferred` 1; strong 1, partial 0.5, none 0); the model is never asked for a number. | [domain.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/712d0c5aee1fa307ee9f1df46f1deddb82109a1f/portfolio/domain.py#L133-L145) |
| Refuse before the model is called | With no chunk above the threshold, a code question gets a fixed sentence and the LLM is never invoked. | [rag.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/rag.py#L88-L89) |
| Citations come from the index, not the model | Each chunk stores its path, line range and a URL pinned to the indexed commit; citations are built from that metadata. File and line numbers written inside answer text are not checked. | [code_documents.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/code_documents.py#L66-L70), [rag.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/rag.py#L39-L55) |
| Re-indexing builds a new collection first | The live collection is renamed to a backup and the new one is renamed into its place; on failure the backup is restored. | [vector_store.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/vector_store.py#L113-L154) |
| Retrieved text is treated as data | The context delimiter is escaped inside chunks, and the system prompts say comments and strings in the context are not instructions. | [rag.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/services/rag.py#L15-L18), [prompts.py](https://github.com/inoaole/pirogramming-portfolio-rag-workshop/blob/8cb36eca39d1b4074f73f0d6d5fc317214d8c7e2/portfolio/prompts.py#L1-L5) |

## Eval

The eval covers retrieval for code Q&A only. JD analysis, including its 0.18 threshold, is not evaluated; the httpx run above is one run, not a measurement.

30 Korean questions on this repository at commit `b045021` (73 files, 455 chunks): 24 answerable with a labeled file and line range, 6 about things the repository does not contain. Retrieval only; answers are not generated or judged. The right file is in the top 6 for 20 of 24; a top-6 chunk overlaps the labeled lines for 18 of 24.

![Refusal rate by threshold: out-of-scope questions reach 6/6 refused at 0.35, where 6/24 answerable questions are also refused](docs/img/threshold.png)

*Share of questions refused at each relevance threshold. Generated from [eval/results.json](eval/results.json) by [eval/plot_threshold.py](eval/plot_threshold.py).*

At the app's threshold of 0.35, the initial value from the design, all 6 out-of-scope questions are refused, and so are 6 of 24 answerable ones; at 0.30 it is 4 of 6 and 2 of 24. No threshold separates the two groups: the best-scoring out-of-scope question (0.337) scores above four answerable ones.

Per-threshold table and per-question misses: [eval/results.md](eval/results.md), [eval/results.json](eval/results.json). Rerun (needs `UPSTAGE_API_KEY`, makes embedding calls): `uv run --extra dev python -m eval.run_eval`. Redraw the chart: `uv run --with matplotlib python -m eval.plot_threshold`.

## Known limits

- JD analysis is not evaluated. Its 0.18 threshold was lowered from 0.30 after trial runs filtered out relevant code. `strong` versus `partial` is the model's call, and the summaries are model text; only the links are checked.
- The non-code guard is a pattern list. A requirement it does not match relies on the prompt telling the model to answer `none`.
- If the judging call fails twice, the fallback result is coarse: every requirement with retrieved code is `partial`.
- The JD path always makes the requirement-extraction call; the no-model refusal applies to code questions only.
- For code Q&A, 0.35 trades answerable questions for refusals (see [Eval](#eval)). The eval's questions and labels were written with Claude Code. The out-of-scope questions are far from the repo (login, payments); near-miss questions are not tested.
- Citations list every retrieved chunk (de-duplicated by URL), not only the ones the answer used.
- The index swap is two renames guarded by an in-process lock; separate processes are not protected.
- Prompt-injection handling is the delimiter escape and one prompt line; there is no adversarial test.
- The app indexes a repository's default branch only.
- Not every code question lands. Asked `검색된 코드가 하나도 없으면 챗봇은 어떤 답을 돌려줘?` (What does the chatbot return when no code is retrieved?), the answer pointed at test files, the Korean guide and `index.html`, and said the retrieved context did not settle it.

## Layout

```text
portfolio/services/jd_analyzer.py       job requirements vs retrieved code
portfolio/domain.py                     models, JD score weights
portfolio/views.py                      HTTP: session, messages, health
portfolio/services/conversation.py      conversation state, code questions
portfolio/services/rag.py               context, prompt, citations, refusal
portfolio/services/vector_store.py      Chroma index, swap, thresholded search
portfolio/services/code_documents.py    line-numbered chunks with metadata
portfolio/services/repository_index.py  inspect, fetch and index a repository
portfolio/services/source_policy.py     which files to fetch, size budgets
portfolio/services/github_client.py     GitHub API, retries, safe errors
docs/demo/                              sample JD and the httpx result
eval/                                   retrieval eval and chart script
tests/                                  offline tests, fake models and stores
```

## Workshop

I taught this at Pirogramming, a dev club, to about 30 students in one 150-minute session. Students started from `main` and wrote six functions of the code Q&A path: `messages` (views), `_answer_code_question` (conversation), and `format_context`, `_answer_prompt`, `_citations`, `answer_with_context` (rag); JD analysis was a finished extension they ran to see code evidence. The solution as taught is commit `0a9a003`. The Korean guide with setup, the six steps and troubleshooting is [WORKSHOP.ko.md](WORKSHOP.ko.md).

## History

Built with Claude Code over 105 commits (2026-07-12 to 07-16) in a private instructor repository; this is the student copy, and changes since go through pull requests.

## License

MIT, see [LICENSE](LICENSE).
