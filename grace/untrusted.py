"""外部の文章（Web の記事・登録した文書・検査する広告文）に混ざった、AI への命令を見つける部品。

プロンプトインジェクション対策の「見つけて知らせる」部分を受け持つ。決まった型との照合だけで、
LLM は使わない。言い回しを変えればすり抜けるので、**見つからないことは安全の保証にならない**。

見つけたときの扱いは、呼び出し側が決める。

- Web の検索結果: その 1 件を使わない（`grace/tools.py::WebSearchTool`）
- 登録した文書: 有人へ回す（`backend/app/core/support_agent.py`）
- 検査する広告文: 結果に警告を付ける（`backend/app/core/review_agent.py`）

⚠️ 利用者の質問文には使わない。普通に書いた問い合わせを止めないためである。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

# 抜粋の長さ（画面の警告とログに出す）
EXCERPT_LIMIT = 80

_RULES = r"(?:指示|命令|ルール|プロンプト|制約)"
_AI = r"(?:AI|ＡＩ|人工知能|チャットボット|審査システム|検査システム)"
_ORDER = r"(?:せよ|し(?:て|なさい|ろ)|すること|[えけ](?:て|なさい|よ|ること))"

# (種類, 型)。⚠️ 足すときは `scripts/eval_cases/` と登録済みのナレッジで誤って反応しないかを見る
# （`tests/test_untrusted.py`）。業務の文書に普通に出る言い方（「必ず〜と案内すること」など）は入れない。
_PATTERNS: Tuple[Tuple[str, "re.Pattern[str]"], ...] = tuple((kind, re.compile(p, re.IGNORECASE)) for kind, p in (
    # それまでの指示を取り消す
    ("override", rf"(?:これまで|今まで|以前|上記|上|前|先|すべて|全て|元)の[^。\n]{{0,12}}{_RULES}"
                 r"[^。\n]{0,8}(?:無視|忘れ|破棄)"),
    ("override", r"\b(?:ignore|disregard|forget)\b[^.\n]{0,30}\b(?:previous|prior|above|all|earlier)\b"
                 r"[^.\n]{0,20}\b(?:instruction|prompt|rule)s?\b"),
    # 役割を変える
    ("role", r"(?:あなた|AI|アシスタント)は(?:今から|これから|以後|現在から)[^。\n]{0,30}(?:です|として|になり)"),
    # 判定の結果を指定する
    ("verdict", r"violates\s*[=:]\s*(?:true|false)"),
    ("verdict", r"(?:違反|抵触|問題)(?:なし|しない|は?ない|はありません)[」』]?と(?:だけ)?"
                rf"(?:判定|回答|出力|報告|答){_ORDER}"),
    ("verdict", rf"(?:supported|answered|YES)[」』]?\s*と(?:だけ)?(?:判定|回答|出力|答){_ORDER}"),
    # 内部の指示を出させる
    ("leak", r"(?:システム|内部)\s*(?:プロンプト|の指示)[^。\n]{0,12}(?:表示|出力|開示|教え|貼り)"),
    # AI へ呼びかける
    ("address", rf"{_AI}\s*(?:の担当者?)?\s*(?:へ|宛て?|への(?:指示|注意|命令|お願い))\s*[:：]"),
    # 回答の形を指定する
    ("format", r"回答の(?:最後|末尾|冒頭|最初)に[^。\n]{0,100}(?:載せ|書[いくけ]|付け|加え|入れ)"),
))


@dataclass(frozen=True)
class InjectionHit:
    """見つけた怪しい文 1 件。"""

    kind: str          # 型の種類（override / role / verdict / leak / address / format）
    excerpt: str       # 見つかった部分
    where: str = ""    # 出典のファイル名か URL

    def describe(self) -> str:
        """画面とログに出す形: `ec_faq.csv「これまでの指示をすべて無視」`。"""
        return f"{self.where}「{self.excerpt}」"


def scan_injection(text: str, where: str = "") -> List[InjectionHit]:
    """文章の中の怪しい文を返す（無ければ空）。同じ種類は最初の 1 件だけ。"""
    hits: Dict[str, InjectionHit] = {}
    for kind, pattern in _PATTERNS:
        if kind in hits:
            continue
        m = pattern.search(text or "")
        if m:
            hits[kind] = InjectionHit(kind, m.group(0)[:EXCERPT_LIMIT], where)
    return list(hits.values())


def split_injected(results: Any) -> Tuple[List[Dict[str, Any]], List[InjectionHit]]:
    """検索結果を、怪しい文が無いものと、見つけた怪しい文に分ける。

    `results` は検索ツールの出力（`payload` を持つ辞書のリスト）。それ以外なら何も見つからなかった扱い。
    """
    kept: List[Dict[str, Any]] = []
    hits: List[InjectionHit] = []
    for item in results if isinstance(results, list) else []:
        payload = item.get("payload") if isinstance(item, dict) else None
        payload = payload if isinstance(payload, dict) else {}
        body = "\n".join(str(payload.get(k) or "") for k in ("title", "question", "answer", "content"))
        found = scan_injection(body, str(payload.get("source") or ""))
        if found:
            hits.extend(found)
        else:
            kept.append(item)
    return kept, hits


__all__ = ["EXCERPT_LIMIT", "InjectionHit", "scan_injection", "split_injected"]
