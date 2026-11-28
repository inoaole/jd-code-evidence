from eval.run_eval import load_questions, score


def _hit(path, start, end, relevance):
    return {"path": path, "start_line": start, "end_line": end, "relevance": relevance}


def test_scoring_counts_file_and_line_hits_and_threshold_refusals():
    questions = [
        {"id": "a1", "answerable": True, "gold_path": "x.py", "gold_start": 10, "gold_end": 20},
        {"id": "a2", "answerable": True, "gold_path": "y.py", "gold_start": 1, "gold_end": 5},
        {"id": "u1", "answerable": False},
    ]
    retrievals = {
        "a1": [_hit("x.py", 18, 40, 0.42)],  # overlaps gold lines
        "a2": [_hit("y.py", 30, 60, 0.30), _hit("z.py", 1, 9, 0.25)],  # right file, wrong lines
        "u1": [_hit("z.py", 1, 9, 0.22)],
    }

    result = score(questions, retrievals)

    assert (result["file_recall_at_k"], result["line_hit_at_k"]) == (2, 1)
    assert result["line_misses"] == ["a2"]
    by_t = {s["threshold"]: s for s in result["sweep"]}
    assert by_t[0.20] == {"threshold": 0.20, "answerable_hit": 1, "answerable_refused": 0, "unanswerable_refused": 0}
    assert by_t[0.35] == {"threshold": 0.35, "answerable_hit": 1, "answerable_refused": 1, "unanswerable_refused": 1}
    assert by_t[0.50]["answerable_hit"] == 0


def test_question_set_is_24_answerable_and_6_unanswerable():
    questions = load_questions()
    assert sum(q["answerable"] for q in questions) == 24
    assert sum(not q["answerable"] for q in questions) == 6
    assert len({q["id"] for q in questions}) == 30
