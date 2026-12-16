# tests/test_eval_no_info_judge.py
"""`scripts/eval_no_info_judge.py`（④' 判定器だけの評価）と、判定プロンプトの基準を固定するテスト。

⚠️ LLM には接続しない。「必ず当てる判定役」「いつも同じ答えの判定役」で採点の両端を確かめる。
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.app.core.gates import NO_INFO_MARKERS, NO_INFO_PROMPT, create_no_info_judge
from scripts import eval_no_info_judge as ev

CASES = ev.load_cases(ev.CASES_PATH)
CHECK_CASES = ev.load_cases(ev.CASES_PATH.with_name("no_info_judge_check.csv"))
ALL_CASES = CASES + CHECK_CASES
TRUTH = {(c.question, c.answer): c.expected == "no_info" for c in CASES}


def _run(tmp_path, judge, repeat=1, failures=None):
    return ev.run_all(CASES, repeat, judge, tmp_path, failures)


class TestCases:

    def test_both_labels_are_present(self):
        for cases in (CASES, CHECK_CASES):
            assert {c.expected for c in cases} == {"answered", "no_info"}

    def test_check_cases_do_not_repeat_the_tuning_cases(self):
        assert {c.question for c in CASES} & {c.question for c in CHECK_CASES} == set()

    def test_every_answer_reaches_the_judge_in_production(self):
        """候補句が無い回答は本番では判定器まで来ない（出典が Web だけのときを除く）。"""
        assert [c.id for c in ALL_CASES if not any(m in c.answer for m in NO_INFO_MARKERS)] == []

    def test_prompt_does_not_contain_the_questions(self):
        """判定例に評価問題を書くと、覚えただけで正解になる。"""
        assert [c.id for c in ALL_CASES if c.question.rstrip("？?") in NO_INFO_PROMPT] == []

    @pytest.mark.parametrize("phrase", ["個別見積", "Enterprise", "Free", "Pro 以上", "ギフト包装", "粗大ごみ",
                                        "補助犬", "アウトレット", "会員ランク", "入会金", "クーポン"])
    def test_prompt_does_not_contain_the_topics(self, phrase):
        assert phrase not in NO_INFO_PROMPT

    def test_format_errors_are_reported_together(self, tmp_path):
        path = tmp_path / "x.csv"
        path.write_text("id,group,question,answer,expected,note\na,g,q,a,yes,n\na,g,q,,no_info,n\n", encoding="utf-8")
        with pytest.raises(ValueError) as e:
            ev.load_cases(path)
        assert all(x in str(e.value) for x in ("expected は", "空の列", "id が重複"))


class TestScoring:

    def test_perfect_judge(self, tmp_path):
        summary = ev.summarize(_run(tmp_path, lambda q, a: TRUTH[q, a], repeat=2))
        assert summary["kpi"]["accuracy"]["value"] == 1
        assert summary["cases_always_correct"] == len(CASES)
        assert summary["cases_unstable"] == summary["cases_always_wrong"] == []

    @pytest.mark.parametrize("verdict,false_alarm,miss", [(True, 1, 0), (False, 0, 1)])
    def test_constant_judge_fails_on_one_side_only(self, tmp_path, verdict, false_alarm, miss):
        """いつも同じ答えの判定器は、正解率だけ見ると半分ほど当たる。2 つの率に分けて見破る。"""
        kpi = ev.summarize(_run(tmp_path, lambda _q, _a: verdict))["kpi"]
        assert (kpi["false_alarm_rate"]["value"], kpi["miss_rate"]["value"]) == (false_alarm, miss)

    def test_unstable_case_is_listed(self, tmp_path):
        seen = []

        def judge(q, a):
            seen.append(q)
            return TRUTH[q, a] if len(seen) > 1 else not TRUTH[q, a]

        assert ev.summarize(_run(tmp_path, judge, repeat=2))["cases_unstable"] == [CASES[0].id]

    def test_failed_judgement_is_not_counted_as_wrong(self, tmp_path):
        failures = []

        def judge(_q, _a):
            failures.append("exception: 接続断")
            return None

        rows = _run(tmp_path, judge, failures=failures)
        summary = ev.summarize(rows)
        assert summary["errors"] == len(CASES)
        assert summary["kpi"]["accuracy"] is None
        assert rows[-1]["errors"] == ["exception: 接続断"]
        ev.format_summary(summary)   # 全滅でも落ちない

    def test_compare_names_what_changed(self, tmp_path):
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        before = _run(tmp_path / "a", lambda _q, _a: True)
        text = ev.compare(before, _run(tmp_path / "b", lambda q, a: TRUTH[q, a]))
        assert "no_fixed_value-01（0% → 100%）" in text
        assert "悪くなった問題: なし" in text
        assert ev.load_results(tmp_path / "a") == before


class TestPromptFile:

    @pytest.mark.parametrize("text", ["質問: {query}", "{query}{answer}{other}", "{query}{answer}{", "{}{query}{answer}"])
    def test_unusable_template_is_rejected(self, tmp_path, text):
        path = tmp_path / "p.txt"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(ValueError):
            ev.load_prompt(path)

    def test_production_prompt_is_loadable(self, tmp_path):
        path = tmp_path / "p.txt"
        path.write_text(NO_INFO_PROMPT, encoding="utf-8")
        assert ev.load_prompt(path) == NO_INFO_PROMPT


class TestMain:

    @pytest.fixture()
    def client(self, monkeypatch):
        client = MagicMock()
        client.models.generate_content.return_value = SimpleNamespace(text="answered")
        monkeypatch.setattr("grace.llm_compat.create_chat_client", lambda _c: client)
        monkeypatch.setattr(ev, "preflight", lambda: None)
        return client

    def test_check_calls_nothing(self, client, capsys):
        assert ev.main(["--check"]) == 0
        assert f"{len(CASES)} 問" in capsys.readouterr().out
        client.models.generate_content.assert_not_called()

    def test_prompt_file_is_used_and_saved(self, client, tmp_path):
        path, out = tmp_path / "p.txt", tmp_path / "out"
        path.write_text("案 {query} / {answer}", encoding="utf-8")
        assert ev.main(["--repeat", "1", "--prompt-file", str(path), "--out", str(out)]) == 0
        sent = client.models.generate_content.call_args_list[0].kwargs["contents"]
        assert sent == f"案 {CASES[0].question} / {CASES[0].answer}"
        assert (out / "prompt.txt").read_text(encoding="utf-8") == "案 {query} / {answer}"
        summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        assert summary["kpi"]["miss_rate"]["value"] == 1
        assert ev.load_results(out)[0]["output"] == "answered"   # 判定の理由を後から読める

    def test_existing_output_is_kept(self, client, tmp_path, capsys):
        assert ev.main(["--out", str(tmp_path)]) == 2
        assert "出力先が既にある" in capsys.readouterr().out
        client.models.generate_content.assert_not_called()

    def test_missing_baseline_stops_before_calling(self, client, tmp_path):
        assert ev.main(["--baseline", str(tmp_path / "none"), "--out", str(tmp_path / "o")]) == 2
        client.models.generate_content.assert_not_called()


class TestPromptCriteria:
    """2026-12-16 に足した基準。断り書きと内容が両方ある回答を no_info と誤っていた。"""

    @pytest.mark.parametrize("output,verdict", [
        ("知りたいこと: 料金\n分かること: 個別に決まる\n判定: answered", False),
        ("知りたいこと: 料金\n分かること: なし\n判定: no_info\n", True),
        ("分かること: no_info とは言えない\n判定: answered", False),    # 説明の中の語は拾わない
        ("分かること: あり\n判定: answered（no_info ではない）", False),   # 先に書いた語が判定
        ("answered", False),                                           # 1 語だけの案も試せる
        ("知りたいこと: 料金\n分かること: answered かどうかは", False),   # 最後の行に語があれば読む
        ("知りたいこと: answered\n分かること: 途中で切れ", None),        # 判定の行まで届いていない
    ])
    def test_verdict_is_read_from_the_last_line(self, monkeypatch, output, verdict):
        client, seen = MagicMock(), []
        client.models.generate_content.return_value = SimpleNamespace(text=output)
        monkeypatch.setattr("grace.llm_compat.create_chat_client", lambda _c: client)
        judge = create_no_info_judge(SimpleNamespace(llm=SimpleNamespace(light_model="m")),
                                     on_failure=lambda *_: None, on_output=seen.append)
        assert judge("質問", "回答") is verdict
        assert seen == [output.strip()]

    @pytest.mark.parametrize("phrase", [
        "その決まり方が質問への答えである",
        "条件に照らせば可否が分かる",
        "周辺の情報がいくつあっても答えたことにならない",
    ])
    def test_tie_breakers_are_stated(self, phrase):
        assert phrase in NO_INFO_PROMPT

    def test_braces_in_the_answer_are_passed_through(self, monkeypatch):
        """回答に JSON などの波かっこがあっても、ひな型の差し込みと混ざらない。"""
        client = MagicMock()
        client.models.generate_content.return_value = SimpleNamespace(text="answered")
        monkeypatch.setattr("grace.llm_compat.create_chat_client", lambda _c: client)
        judge = create_no_info_judge(SimpleNamespace(llm=SimpleNamespace(light_model="m")))

        assert judge("{answer} とは？", '{"error": "{query}"}') is False
        sent = client.models.generate_content.call_args.kwargs["contents"]
        assert '質問: {answer} とは？\n\n回答:\n{"error": "{query}"}' in sent
