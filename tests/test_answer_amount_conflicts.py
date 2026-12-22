"""回答の合計金額の書き間違い（テーマ1）。

実測（2026-12-19・ec）: 「4000 円の品物を代金引換で沖縄へ。品物代のほかに、全部でいくら？」（正解 1,760円）に、
「結論：合計は 5,210円」と書き始め、途中で「正しい合計は 5,760円」と訂正した回答がそのまま表示された。

- 構成ルール 2 で、式を先に書かせる
- それでも式と合計が食い違ったら、`ReasoningTool` が 1 回だけ書き直させる
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from grace.config import GraceConfig
from grace.tools import ReasoningTool, find_amount_conflicts

QUESTION = "4000 円の品物を、代金引換で沖縄へ送ってもらいます。品物代のほかに、全部でいくらかかりますか？"
SOURCES = [
    {"score": 0.9, "collection": "ec_faq_anthropic", "payload": {
        "question": "送料はいくらかかりますか？", "source": "ec_faq.csv",
        "answer": "全国一律550円（税込）です。合計5000円（税込）以上のご注文で送料無料になります。沖縄・離島は追加送料880円がかかります。"}},
    {"score": 0.8, "collection": "ec_faq_anthropic", "payload": {
        "question": "代金引換の手数料はいくらですか？", "source": "ec_faq.csv",
        "answer": "代金引換手数料は一律330円（税込）です。合計10000円以上のご注文では無料になります。"}},
]
SOURCES_TEXT = "\n".join(s["payload"]["answer"] for s in SOURCES)
# 実際に表示された回答（根拠の節は省略）
WRONG = """結論：合計は **5,210円（税込）** です。

**内訳**
- 品物代：4,000円
- 送料：550円（全国一律）＋ 沖縄の追加送料880円 ＝ 1,430円
- 代引手数料：330円

4,000円 + 1,430円 + 330円 = **5,760円**

申し訳ありません、上記の冒頭の合計に誤りがありました。正しい合計は **5,760円（税込）** です。"""
RIGHT = "550円（送料） + 880円（沖縄の追加送料） + 330円（代引手数料） = 1,760円\n\n品物代のほかに、合計 **1,760円（税込）** かかります。"


class TestFindAmountConflicts:
    def test_実際に出た書き間違いを見つける(self):
        found = find_amount_conflicts(WRONG, QUESTION, SOURCES_TEXT)

        assert any("5,210円" in c for c in found)
        assert any("訂正" in c for c in found)

    @pytest.mark.parametrize("answer", [
        "550円 + 880円 + 330円 = 1,670円です。",
        "送料550円＋追加送料880円＝１，４００円",
        "550円 + 880円 + 330円 = 1,760円。合計は 1,430円です。",
    ])
    def test_計算や合計の間違いを見つける(self, answer):
        assert find_amount_conflicts(answer, QUESTION, SOURCES_TEXT)

    @pytest.mark.parametrize("answer", [
        RIGHT,
        # 実際に出た正しい回答
        "品物代のほかに**合計1,760円**かかります。\n**計算**：550円 + 880円 + 330円 = 1,760円（品物代と合わせたお支払い総額は5,760円です）\n"
        "合計5,000円（税込）以上のご注文で送料無料になります。",
        # 式の途中から読むと合わなく見えるもの・足し算以外が入るもの
        "1,000円×2 + 550円 + 330円 = 2,880円",
        "- 商品単価1,000円×数量2 + 送料550円 = 2,550円",
        "4,000円 + 550円 − 500円 = 4,050円。合計は 4,050円です。",
        "550円 + 10% = 605円",
        "1万円 + 500円 = 10,500円",
        "- 550円 + 880円 = 1,430円",
        # 掛け算の結果を足した合計
        "550円 + 880円 = 1,430円\n1,000円 × 3 = 3,000円\n1,430円 + 3,000円 = 4,430円\n合計は 4,430円です。",
        # 式が無い回答
        "合計10000円以上のご注文では無料になります。",
        "ご案内に誤りがありました場合はご連絡ください。",
        "", None,
    ])
    def test_正しい回答は引っかけない(self, answer):
        assert find_amount_conflicts(answer, QUESTION) == []

    def test_質問や参照情報の金額は合計の間違いとみなさない(self):
        answer = "合計 12,000円のご注文です。550円 + 880円 = 1,430円"

        assert find_amount_conflicts(answer)
        assert find_amount_conflicts(answer, "合計 12000 円の注文で") == []
        assert find_amount_conflicts(answer, "", "合計 12000 円の注文で") == []


def _tool(*replies):
    """`replies` を順に返す ReasoningTool と、送ったプロンプトの記録。"""
    sent, queue = [], list(replies)

    def generate_content(model, contents, config):
        sent.append(contents)
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(text=reply, usage_metadata=SimpleNamespace(
            prompt_token_count=100, candidates_token_count=10))

    tool = ReasoningTool.__new__(ReasoningTool)
    tool.config, tool.model_name = GraceConfig(), "stub"
    tool.client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    return tool, sent


class TestRewrite:
    def test_食い違う回答は書き直したものを返す(self):
        tool, sent = _tool(WRONG, RIGHT)

        result = tool.execute(QUESTION, sources=SOURCES)

        assert result.output == RIGHT
        assert len(sent) == 2
        assert "5,210円" in sent[1] and "【書き直し】" in sent[1]
        assert result.confidence_factors["token_usage"] == {"input_tokens": 200, "output_tokens": 20}

    def test_正しい回答では呼び直さない(self):
        tool, sent = _tool(RIGHT)

        assert tool.execute(QUESTION, sources=SOURCES).output == RIGHT
        assert len(sent) == 1

    @pytest.mark.parametrize("second", [WRONG, "", RuntimeError("API error")])
    def test_書き直しで直らなければ元の回答のまま(self, second):
        tool, sent = _tool(WRONG, second)

        result = tool.execute(QUESTION, sources=SOURCES)

        assert result.success and result.output == WRONG
        assert len(sent) == 2   # 書き直しは 1 回だけ


def test_合計を聞かれたときは式を先に書かせる():
    tool, _ = _tool()
    rule2 = tool._build_prompt(QUESTION, None, SOURCES).split("2. **判明した事実を優先**")[1].split("3. **")[0]

    assert "式を先に書き" in rule2
    assert "求めている範囲のものだけ" in rule2
    # 計算の要らない質問で、この決まりが回答に漏れた（2026-12-22 の評価 hop-09）
    assert "この決まりや、考えた過程は回答に書かない" in rule2
