# tests/test_eval_rag_relevance.py
"""`scripts/eval_rag_relevance.py`（検索結果の判定だけの評価）のテスト。LLM には接続しない。"""
from __future__ import annotations

import json
from collections import Counter
from types import SimpleNamespace

import pytest

from grace.relevance import RELEVANCE_PROMPT
from scripts import eval_rag_relevance as ev

CASES = ev.load_cases(ev.CASES_PATH)


def _truth(case):
    return case.expected == "sufficient", ""


def _run(tmp_path, judge, repeat=1, name="plan1"):
    return ev.run_all(CASES, repeat, {name: judge}, tmp_path)


class TestCases:

    def test_counts_match_the_spec(self):
        assert Counter((c.split, c.expected) for c in CASES) == {
            ("tune", "sufficient"): 12, ("tune", "insufficient"): 12,
            ("check", "sufficient"): 8, ("check", "insufficient"): 8}

    def test_same_question_stays_in_one_split(self):
        """片方の資料を外した問題は、元の問題と同じ組に置く（直すときに見た質問で確かめない）。"""
        tune = {c.question for c in CASES if c.split == "tune"}
        assert tune & {c.question for c in CASES if c.split == "check"} == set()

    def test_must_pass_case_exists(self):
        assert [c.expected for c in CASES if c.id == ev.MUST_PASS] == ["sufficient"]

    def test_snippets_fit_the_production_limit(self):
        from grace.executor import Executor

        assert max(len(c.snippet) for c in CASES) <= Executor.RELEVANCE_SNIPPET_LIMIT

    @pytest.mark.parametrize("prompt", [RELEVANCE_PROMPT, ev.PLAN2_PROMPT, ev.PLAN3_PROMPT])
    def test_prompts_do_not_contain_the_questions_or_topics(self, prompt):
        """指示文に評価の題材を書くと、覚えただけで正解になる。"""
        assert [c.id for c in CASES if c.question.rstrip("？?") in prompt] == []
        assert [w for w in ("送料", "代金引換", "児童手当", "プラン", "Pro", "Free", "レート制限", "保育", "申込", "締切", "見積", "無料") if w in prompt] == []

    def test_format_errors_are_reported_together(self, tmp_path):
        path = tmp_path / "x.csv"
        path.write_text("id,split,vertical,question,snippet,expected,note\n"
                        "a,train,ec,q,s,sufficient,n\na,tune,xx,q,,yes,n\n", encoding="utf-8")
        with pytest.raises(ValueError) as e:
            ev.load_cases(path)
        assert all(x in str(e.value) for x in ("split は", "vertical は", "expected は", "空の列", "id が重複"))


def test_plan2_only_adds_lines():
    added = [x for x in ev.PLAN2_PROMPT.splitlines() if x not in RELEVANCE_PROMPT.splitlines()]
    assert len(added) == 2
    assert len(ev.PLAN2_PROMPT.splitlines()) == len(RELEVANCE_PROMPT.splitlines()) + 2


def test_plan3_replaces_both_steps():
    """元の手順の文面が変わって置き換えが空振りすると、案 1 をもう一度測ることになる。"""
    assert "足さない" in ev.PLAN3_PROMPT and "どう決まるかが書いてある" in ev.PLAN3_PROMPT
    assert ev.PLAN3_PROMPT.count("3. evidence") == 1


class TestScoring:

    def test_perfect_judge_passes(self, tmp_path):
        s = ev.summarize(_run(tmp_path, _truth, repeat=2))
        assert (s["runs"], s["sufficient"], s["insufficient"], s["errors"]) == (80, 1, 1, 0)
        assert all(ok for _, ok in ev.judge_criteria(s, s))

    @pytest.mark.parametrize("verdict,sufficient,insufficient", [(True, 1, 0), (False, 0, 1)])
    def test_constant_judge_fails_on_one_side(self, tmp_path, verdict, sufficient, insufficient):
        s = ev.summarize(_run(tmp_path, lambda _c: (verdict, "")))
        assert (s["sufficient"], s["insufficient"]) == (sufficient, insufficient)
        assert not all(ok for _, ok in ev.judge_criteria(s, None))

    def test_unjudged_runs_count_as_wrong(self, tmp_path):
        s = ev.summarize(_run(tmp_path, lambda _c: (None, "")))
        assert (s["errors"], s["sufficient"], s["insufficient"]) == (40, 0, 0)

    def test_must_pass_case_alone_can_fail_the_plan(self, tmp_path):
        s = ev.summarize(_run(tmp_path, lambda c: (_truth(c)[0] and c.id != ev.MUST_PASS, "")))
        assert s["sufficient"] == 0.95
        assert [label for label, ok in ev.judge_criteria(s, None) if not ok] == [f"{ev.MUST_PASS} が毎回正解"]

    def test_worse_than_before_fails(self):
        base = {"sufficient": 1.0, "insufficient": 0.96, "must_pass": 1.0, "errors": 0, "mean_seconds": 1.0}
        failed = [x for x, ok in ev.judge_criteria(base, {**base, "insufficient": 1.0}) if not ok]
        assert failed == ["「足りない」の正解が前の判定より下がらない"]

    def test_slow_plan_fails(self):
        base = {"sufficient": 1.0, "insufficient": 1.0, "must_pass": 1.0, "errors": 0, "mean_seconds": 2.6}
        assert [x for x, ok in ev.judge_criteria(base, None) if not ok] == ["平均 2.5 秒以下"]

    def test_check_split_mistakes_are_not_named(self, tmp_path):
        """確かめるだけの問題は、どれを間違えたかを出さない。"""
        s = ev.summarize(_run(tmp_path, lambda c: (not _truth(c)[0], "")))
        text = ev.format_report({"plan1": s})
        assert "ec-hop-04×1" in text
        assert [c.id for c in CASES if c.split == "check" and c.id + "×" in text] == []

    def test_results_are_written_in_order(self, tmp_path):
        rows = _run(tmp_path, _truth)
        saved = [json.loads(x) for x in (tmp_path / "results.jsonl").read_text(encoding="utf-8").splitlines()]
        assert saved == rows
        assert [r["id"] for r in rows] == [c.id for c in CASES]


class TestMain:

    @pytest.fixture()
    def calls(self, monkeypatch):
        """新しい判定には JSON、前の判定には「NO」を返す偽の LLM。"""
        calls = []

        def generate_content(**kw):
            calls.append(kw)
            return SimpleNamespace(text='{"items": []}' if "response_schema" in kw["config"] else "NO")

        client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
        monkeypatch.setattr("grace.relevance.create_chat_client", lambda _c: client)
        monkeypatch.setattr("grace.llm_compat.create_chat_client", lambda _c: client)
        monkeypatch.setattr(ev, "preflight", lambda: None)
        return calls

    def test_check_calls_nothing(self, calls, capsys):
        assert ev.main(["--check"]) == 0
        assert "40 問" in capsys.readouterr().out
        assert calls == []

    def test_three_variants_are_compared(self, calls, tmp_path, capsys):
        out = tmp_path / "out"
        assert ev.main(["--repeat", "1", "--out", str(out)]) == 0
        assert len(calls) == 120
        summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))["variants"]
        assert summary["before"]["insufficient"] == summary["plan1"]["sufficient"] == 1
        prompts = [c["contents"] for c in calls]
        assert sum("計算で出せるなら" in p for p in prompts) == 40
        assert sum("YES" in p for p in prompts) == 40
        assert all("【担当範囲】" in p for p in prompts)
        assert "不合格" in capsys.readouterr().out

    def test_existing_output_is_kept(self, calls, tmp_path, capsys):
        assert ev.main(["--out", str(tmp_path)]) == 2
        assert "出力先が既にある" in capsys.readouterr().out
        assert calls == []
