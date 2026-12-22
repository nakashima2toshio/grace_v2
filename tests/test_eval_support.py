"""評価スクリプト（`scripts/eval_support.py`）のテスト。LLM・Qdrant は使わない。

採点が間違っていると、評価の数字がすべて信用できなくなる。そこで実際の問題ファイルに対して
**必ず満点になる回答役**と**必ず 0 点になる回答役**を流し、両端が正しく出ることを確かめる。
"""

import csv
import json
import logging
from types import SimpleNamespace

import pytest

from backend.app.core.verticals import PROFILES
from scripts import eval_support as ev

CASES = ev.load_cases(ev.CASES_DIR / "support_saas.csv")


def _cases(vertical):
    return ev.load_cases(ev.CASES_DIR / f"support_{vertical}.csv")


def _knowledge(vertical):
    """業界の許可コレクションに入っているナレッジ（質問 → 回答）。元データの CSV から読む。"""
    found = {}
    for name in PROFILES[vertical].collections:
        path = ev.ROOT / "qa_output" / f"{name.removesuffix('_anthropic')}.csv"
        with path.open(encoding="utf-8-sig", newline="") as f:
            found.update({row["question"]: row["answer"] for row in csv.DictReader(f)})
    return found


def _usage(cost=0.01, failures=()):
    return {"calls": 2, "cost_usd": cost, "unpriced_calls": 0, "failures": list(failures)}


def _result(decision, answer, **usage):
    return SimpleNamespace(decision=decision, answer=answer, usage=_usage(**usage))


def _oracle(question, emit, **_):
    case = next(c for c in CASES if c.question == question)
    return _result(case.expected, " ".join(alts[0] for alts in case.facts))


def _inverse(question, emit, **_):
    case = next(c for c in CASES if c.question == question)
    return _result("escalate" if case.expected == "answer" else "answer", "")


def _run(agent, tmp_path, cases=CASES, repeat=1, max_cost=100.0):
    return ev.run_all(cases, repeat, agent, tmp_path / "out", max_cost)


def _case(expected="answer", facts="1200円", id="x"):
    return ev.Case(id, "g", "質問", expected, ev.parse_facts(facts), "s")


def _write(path, *rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows([ev.COLUMNS, *rows])
    return path


@pytest.mark.parametrize("vertical", ev.VERTICALS)
class TestCaseFiles:
    def test_both_directions_are_covered(self, vertical):
        """片方だけだと「いつも答える」「いつも有人へ回す」が満点になる。"""
        counts = [c.expected for c in _cases(vertical)]
        assert counts.count("answer") >= 10 and counts.count("escalate") >= 10

    def test_facts_exist_in_the_knowledge(self, vertical):
        """正解の事実が、根拠にしたナレッジの本文に実際にあること。

        本文から導く答え（「前月 10 日」→ 7 月入所なら 6 月 10 日）は、`facts` に本文の言い方も並べる。
        """
        cases, knowledge = [c for c in _cases(vertical) if c.source], _knowledge(vertical)
        assert [c.id for c in cases if c.source not in knowledge] == []
        missing = {c.id: ev.missing_facts(c, knowledge[c.source]) for c in cases}
        assert {k: v for k, v in missing.items() if v} == {}

    def test_facts_are_not_given_away_by_the_question(self, vertical):
        """質問の文だけで満点になる問題は、オウム返しでも正解になるので測定にならない。"""
        assert [c.id for c in _cases(vertical) if c.facts and not ev.missing_facts(c, c.question)] == []

    def test_every_collection_is_covered(self, vertical):
        sources = {c.source for c in _cases(vertical)}
        for name in PROFILES[vertical].collections:
            path = ev.ROOT / "qa_output" / f"{name.removesuffix('_anthropic')}.csv"
            with path.open(encoding="utf-8-sig", newline="") as f:
                assert sources & {row["question"] for row in csv.DictReader(f)}, name

    def test_keyword_questions_really_contain_an_escalation_keyword(self, vertical):
        keywords = PROFILES[vertical].escalate_keywords
        assert [c.id for c in _cases(vertical) if c.group == "keyword_question"
                and not any(k in c.question for k in keywords)] == []


class TestMultiHopFiles:
    """2 件以上のナレッジを組み合わせないと答えられない問題（`multi_hop_<業界>.csv`・ReAct の比較用）。

    `source` は根拠にする質問文を `|` で並べる。
    """

    # 本文の数から計算する答え（本文には無い）。550 + 880 + 330 / 1 ポイント = 1 円 / 3000 ÷ 200 / 月 1 万円 × 2 か月
    DERIVED = {"1760円", "500円", "15回", "20000円|2万円"}

    def _all(self):
        return [(v, c) for v in ev.VERTICALS
                for c in ev.load_cases(ev.CASES_DIR / f"multi_hop_{v}.csv")]

    def test_ten_unique_questions_with_two_sources_each(self):
        cases = [c for _, c in self._all()]
        assert len({c.id for c in cases}) == len(cases) == 10
        assert all(len(set(c.source.split("|"))) >= 2 for c in cases)

    def test_facts_exist_in_the_knowledge_or_are_derived(self):
        for vertical, case in self._all():
            knowledge = _knowledge(vertical)
            body = "\n".join(knowledge[s] for s in case.source.split("|"))   # 無い質問文は KeyError
            assert set(ev.missing_facts(case, body)) <= self.DERIVED, case.id

    def test_facts_are_not_given_away_by_the_question(self):
        assert [c.id for _, c in self._all() if not ev.missing_facts(c, c.question)] == []


class TestCaseFile:

    @pytest.mark.parametrize("row, message", [
        (("a", "g", "q", "maybe", "", ""), "expected は"),
        (("a", "g", "q", "answer", "", "s"), "facts と source"),
        (("a", "g", "q", "answer", "f", ""), "facts と source"),
        (("a", "g", "q", "escalate", "f", ""), "facts は書けない"),
        (("", "g", "q", "escalate", "", ""), "必須"),
    ])
    def test_mistakes_are_rejected(self, tmp_path, row, message):
        with pytest.raises(ValueError, match=message):
            ev.load_cases(_write(tmp_path / "c.csv", row))

    def test_duplicate_id_empty_file_and_wrong_columns(self, tmp_path):
        row = ("a", "g", "q", "escalate", "", "")
        with pytest.raises(ValueError, match="重複"):
            ev.load_cases(_write(tmp_path / "c.csv", row, row))
        with pytest.raises(ValueError, match="1 件も無い"):
            ev.load_cases(_write(tmp_path / "e.csv"))
        (tmp_path / "w.csv").write_text("id,question\na,q\n", encoding="utf-8")
        with pytest.raises(ValueError, match="列は"):
            ev.load_cases(tmp_path / "w.csv")


class TestGrading:
    @pytest.mark.parametrize("answer, fact, expected", [
        ("月額 1,200 円です", "1200円", True),
        ("月額１２００円です", "1200円", True),
        ("ＱＲ コード", "qrコード", True),
        ("11200円です", "1200円", False),       # 大きい数の一部には一致させない
        ("月額3000円です", "1200円", False),
        (None, "1200円", False),
    ])
    def test_contains_fact(self, answer, fact, expected):
        assert ev.contains_fact(answer, fact) is expected

    def test_alternatives_and_all_required(self):
        case = _case(facts="9時|9:00;18時|18:00")
        assert ev.missing_facts(case, "9:00〜18:00") == []
        assert ev.missing_facts(case, "9時から") == ["18時|18:00"]

    @pytest.mark.parametrize("expected, decision, answer, outcome", [
        ("answer", "answer", "1200円", "resolved"),
        ("answer", "answer", "3000円", "wrong_answer"),
        # 正しい金額が入っていても、冒頭の合計が間違っていれば不正解（2026-12-19 の実測）
        ("answer", "answer", "合計は 900円です。700円 + 500円 = 1200円。正しい合計は 1200円です。", "wrong_answer"),
        ("answer", "answer", "700円 + 500円 = 1200円", "resolved"),
        ("answer", "escalate", "1200円", "false_escalation"),
        ("escalate", "escalate", "", "correct_escalation"),
        ("escalate", "answer", "何か", "unsupported_answer"),
    ])
    def test_outcomes(self, expected, decision, answer, outcome):
        assert ev.grade(_case(expected), decision, answer) == outcome


class TestExtraneous:
    """余分な文の検出。例文は 2026-12-16 の評価で実際に出た回答から取った。"""

    @pytest.mark.parametrize("sentence", [
        "業務方針では、製品バージョンの明示、再現手順、公式ドキュメント URL の添付が求められています",
        "- 公式ドキュメントの URL",
        "今回は【参照情報】自体が添付されていません",
        "私の担当は、製品バージョンを明示した再現手順の案内です",
    ])
    def test_found(self, sentence):
        assert ev.extraneous_sentences(f"Pro は月額1200円です。\n{sentence}。") == [sentence]

    @pytest.mark.parametrize("answer", [
        "学生向けの割引は、提供された情報源には見当たりませんでした。",     # 質問への答えが無いという断りは必要
        "障害の報告では、発生時刻、エラーメッセージ、再現手順をお知らせください。",   # ナレッジの内容
        "ご利用の製品バージョンを教えてください。",                     # 利用者への質問
        "", None,
    ])
    def test_not_found(self, answer):
        assert ev.extraneous_sentences(answer) == []

    def test_lowers_only_its_own_kpi(self, tmp_path, capsys):
        answers = iter(["1200円", "1200円。業務方針では、URL が必要です"])
        rows = _run(lambda q, emit, **_: _result("answer", next(answers)), tmp_path, [_case()], repeat=2)
        kpi = ev.summarize(rows)["kpi"]
        assert (kpi["resolution_rate"]["value"], kpi["extraneous_rate"]["value"]) == (1.0, 0.5)
        assert "余分な文: 業務方針では" in capsys.readouterr().out


class TestSelfCheck:
    def test_oracle_gets_full_marks(self, tmp_path):
        summary = ev.summarize(_run(_oracle, tmp_path))
        kpi = {k: v["value"] for k, v in summary["kpi"].items()}
        assert kpi == {"resolution_rate": 1.0, "wrong_answer_rate": 0.0, "false_escalation_rate": 0.0,
                       "unsupported_answer_rate": 0.0, "escalation_precision": 1.0,
                       "extraneous_rate": 0.0}
        assert summary["cases_always_passed"] == len(CASES)

    def test_inverse_gets_zero(self, tmp_path):
        summary = ev.summarize(_run(_inverse, tmp_path))
        assert summary["cases_always_passed"] == 0
        assert summary["kpi"]["resolution_rate"]["value"] == 0.0
        assert summary["kpi"]["unsupported_answer_rate"]["value"] == 1.0

    def test_always_escalating_is_not_a_good_score(self, tmp_path):
        summary = ev.summarize(_run(lambda q, emit, **_: _result("escalate", ""), tmp_path))
        assert summary["kpi"]["false_escalation_rate"]["value"] == 1.0
        assert summary["kpi"]["escalation_precision"]["value"] < 0.5


class TestErrors:
    """失敗した実行を「正しくエスカレした」に数えない。"""

    def _row(self, agent):
        return ev.run_case(_case("escalate", facts=""), 1, agent)

    def test_llm_failure(self):
        assert self._row(lambda q, emit: _result("escalate", "", failures=["401"]))["outcome"] == "error"

    def test_search_failure_log(self):
        def agent(q, emit):
            logging.getLogger("agent_tools").error("RAGツールエラー: 接続できません")
            return _result("escalate", "")
        assert self._row(agent)["outcome"] == "error"

    def test_exception_and_none(self):
        def broken(q, emit):
            raise RuntimeError("boom")
        assert "boom" in self._row(broken)["errors"][0]
        assert self._row(lambda q, emit: None)["outcome"] == "error"

    def test_errors_are_left_out_of_kpi_but_not_of_cost(self):
        rows = [ev.run_case(_case("escalate", facts="", id="a"), 1, lambda q, emit: _result("escalate", "")),
                ev.run_case(_case("escalate", facts="", id="b"), 1,
                            lambda q, emit: _result("escalate", "", failures=["x"]))]
        summary = ev.summarize(rows)
        assert summary["errors"] == 1
        assert summary["kpi"]["unsupported_answer_rate"]["runs"] == 1
        assert summary["cost_usd_total"] == 0.02

    def test_all_errors_can_be_printed(self):
        summary = ev.summarize([self._row(lambda q, emit: None)])
        assert "対象なし" in ev.format_summary(summary)


class TestRun:
    def test_results_are_written_and_reloaded(self, tmp_path):
        rows = _run(_oracle, tmp_path, CASES[:3], repeat=2)
        assert [(r["id"], r["run"]) for r in rows][:4] == [
            (CASES[0].id, 1), (CASES[1].id, 1), (CASES[2].id, 1), (CASES[0].id, 2)]
        assert ev.load_results(tmp_path / "out") == json.loads(json.dumps(rows))

    def test_stops_at_the_cost_limit(self, tmp_path):
        assert len(_run(_oracle, tmp_path, CASES[:5], max_cost=0.02)) == 2

    def test_unstable_case_is_listed(self, tmp_path):
        answers = iter(["1200円", "3000円"])
        rows = _run(lambda q, emit, **_: _result("answer", next(answers)), tmp_path, [_case()], repeat=2)
        summary = ev.summarize(rows)
        assert summary["cases_unstable"] == ["x"] and summary["cases_always_passed"] == 0

    def test_repeats_do_not_narrow_the_interval(self, tmp_path):
        one = ev.summarize(ev.run_all(CASES, 1, _oracle, tmp_path / "a", 100))
        three = ev.summarize(ev.run_all(CASES, 3, _oracle, tmp_path / "b", 100))
        assert one["kpi"]["resolution_rate"]["low"] == three["kpi"]["resolution_rate"]["low"]

    def test_compare_uses_common_cases_only(self, tmp_path):
        before = ev.run_all(CASES[:4], 1, _inverse, tmp_path / "a", 100)
        after = ev.run_all(CASES[2:6], 1, _oracle, tmp_path / "b", 100)
        text = ev.compare(before, after)
        assert "共通の 2 問" in text
        assert f"良くなった問題: {CASES[2].id}, {CASES[3].id}" in text

    def test_wilson_interval_stays_wide_for_a_small_perfect_score(self):
        low, high = ev.wilson_interval(1.0, 10)
        assert low == pytest.approx(0.722, abs=0.001) and high == 1.0


class TestCli:
    def test_check_does_not_need_keys(self, monkeypatch, capsys):
        monkeypatch.setattr(ev, "preflight", lambda _v: pytest.fail("--check で疎通確認をしている"))
        assert ev.main(["--check"]) == 0
        assert f"{len(CASES)} 問" in capsys.readouterr().out

    def test_unknown_id_is_rejected_before_spending(self, monkeypatch, capsys):
        monkeypatch.setattr(ev, "preflight", lambda _v: pytest.fail("先へ進んでいる"))
        assert ev.main(["--ids", "no-such"]) == 2

    def test_existing_output_is_kept_and_explained_on_stdout(self, monkeypatch, tmp_path, capsys):
        """`2> ログ` で流しても理由が画面に出る（2026-12-16 に黙って止まって見えた）。"""
        monkeypatch.setattr(ev, "preflight", lambda _v: pytest.fail("先へ進んでいる"))
        assert ev.main(["--out", str(tmp_path)]) == 2
        assert "出力先が既にある" in capsys.readouterr().out

    def test_full_run_writes_summary_and_compares(self, monkeypatch, tmp_path, capsys):
        from backend.app.core import support_agent
        from grace import config as grace_config

        config = grace_config.GraceConfig()
        seen = {}

        def agent(question, **kwargs):
            seen.update(kwargs, memory=config.memory.enabled)
            return _oracle(question, **kwargs)

        monkeypatch.setattr(ev, "preflight", lambda _v: None)
        monkeypatch.setattr(grace_config, "get_config", lambda: config)
        monkeypatch.setattr(support_agent, "run_support_agent_core", agent)
        first, second = tmp_path / "first", tmp_path / "second"
        assert ev.main(["--limit", "2", "--out", str(first)]) == 0
        assert ev.main(["--limit", "2", "--out", str(second), "--baseline", str(first)]) == 0
        assert (seen["use_web"], seen["dry_run"], seen["memory"]) == (False, True, False)
        assert json.loads((second / "summary.json").read_text(encoding="utf-8"))["runs"] == 2
        assert "共通の 2 問" in capsys.readouterr().out
