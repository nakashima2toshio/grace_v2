"""社内検索の結果で質問に答えられるかの判定（RAG 適合性の判定）。

`Executor` が社内検索の直後に呼ぶ。足りないと出たら Web 検索を**追加**で行う（社内検索の結果は捨てない）。

以前は「YES か NO とだけ答える」形だったので、モデルは考える前に結論を書いていた。保存ログ 80 回のうち 37 回は
指示に反して説明を続け、NO と書いたあとの説明で「根拠はそろっている」と述べる例が繰り返し出ていた。
そこで、事項ごとに **根拠 → 可否** の順で決まった形に書かせ、全体の結論はコードが決める。

説明書: `grace/docs/relevance.md`
"""
from __future__ import annotations

import logging
import time
from typing import Any, List, Optional

from pydantic import BaseModel, Field

from .llm_compat import create_chat_client

logger = logging.getLogger(__name__)

__all__ = [
    "RELEVANCE_MAX_TOKENS",
    "RELEVANCE_PROMPT",
    "RelevanceItem",
    "RelevanceResponse",
    "build_relevance_prompt",
    "judge_relevance",
]

# 手順 1 の但し書きと手順 3 の 4 つの場合は、評価（2026-12-29・`scripts/eval_rag_relevance.py`）で要ると分かったもの。
# 無いと、聞かれていない事項を足して「満たさない」と付け、「足りる」問題の正解が 97% → 61% に下がる。
RELEVANCE_PROMPT = """以下の【検索結果】が、【ユーザーの質問】に答えるための根拠として使えるかを判定してください。

{scope_block}【手順】
1. 質問が尋ねている事項を items に分けて並べる（1 つなら 1 件）
   質問が答えを求めている事項だけを並べる。検索結果に書いてあるだけの事項、質問が前提として述べているだけの事項、
   尋ねられていない細部（手順・条件・背景など）は足さない
{scope_rule}2. 事項ごとに、根拠になる検索結果の記述を evidence に短く書く（無ければ「なし」）
3. evidence からその事項に答えられるなら satisfied を true にする。次の場合も答えられるとみなす
   - 検索結果の数字や日付の決まりから、計算や当てはめで出せる
   - 対象が「A 以上」のように限られていて、それより下は対象外と分かる
   - 質問の思い込みと違う内容が書いてあり、正しい内容を答えられる
   - 一律の値は無いが、どう決まるかが書いてある
   主題が異なる・尋ねている事柄そのものが書かれていないなら satisfied を false にする

【ユーザーの質問】
{query}

【検索結果】
{snippet}
"""

#: 出力の上限。以前の 256 では、説明が途中で切れていた。
RELEVANCE_MAX_TOKENS = 1024


class RelevanceItem(BaseModel):
    """事項 1 つの判定。

    ⚠️ 項目の順番が、モデルが書く順番になる。`evidence` を `satisfied` より前に置くこと。
    """

    item: str = Field(description="質問が尋ねている事項（短い名詞句）")
    evidence: str = Field(description="根拠になる記述の要点。無ければ「なし」（40 字以内）")
    satisfied: bool = Field(description="evidence からこの事項に答えられるなら true")


class RelevanceResponse(BaseModel):
    """判定の全体。結論（`relevant`）はモデルに書かせず、ここで決める。"""

    items: List[RelevanceItem]

    @property
    def relevant(self) -> bool:
        """全事項を満たすか。担当範囲外の事項しか無く `items` が空なら、調べ足すものが無いので真。"""
        return all(i.satisfied for i in self.items)


def build_relevance_prompt(
    query: str, snippet: str, scope: str = "", prompt: str = RELEVANCE_PROMPT,
) -> str:
    """判定の指示文を組み立てる。

    Args:
        query: 社内検索に使った質問文
        snippet: 整形済みの検索結果（`Executor._format_rag_snippet()` の出力）
        scope: 業界の担当範囲（`llm.prompt_addendum`）。あれば、範囲外の事項を数えないよう 1 行足す
        prompt: ひな型。評価で別の案を試すときだけ渡す
    """
    scope = scope.strip()
    return prompt.format(
        query=query,
        snippet=snippet,
        scope_block=f"【担当範囲】\n{scope}\n\n" if scope else "",
        scope_rule="   担当範囲外の事項は items に入れない\n" if scope else "",
    )


def judge_relevance(
    config: Any, model: str, query: str, snippet: str,
    scope: str = "", prompt: str = RELEVANCE_PROMPT,
) -> Optional[RelevanceResponse]:
    """軽量モデルを 1 回呼び、判定結果を返す。

    判定できなかった（API エラー・途中で切れた・空の返事）ときは `None`。「足りない」と区別するためで、
    どちらに倒すかは呼び出し側が決める（`Executor` は「足りる」とみなす）。
    """
    t0 = time.time()
    try:
        response = create_chat_client(config).models.generate_content(
            model=model,
            contents=build_relevance_prompt(query, snippet, scope, prompt),
            config={
                "temperature": 0.0,
                "max_output_tokens": RELEVANCE_MAX_TOKENS,
                "response_mime_type": "application/json",
                "response_schema": RelevanceResponse,
            },
        )
        result = RelevanceResponse.model_validate_json(response.text or "")
    except Exception as e:
        logger.warning(f"RAG relevance check failed: {e}")
        return None
    logger.info(
        "RAG relevance check (%s): %s -> %s (%.1fs)",
        model, [(i.item, i.satisfied) for i in result.items], result.relevant, time.time() - t0,
    )
    return result
