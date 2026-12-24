"""
GRACE Tools - ツール定義

エージェントが使用するツール（RAG検索、推論、ask_user等）を定義
"""

import ast
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from qdrant_client import QdrantClient

# Import wrappers for robust execution
from regex_mecab import KeywordExtractor

from .config import (
    ExecutorConfig,
    GraceConfig,
    get_config,
    heavy_thinking_budget,
    llm_effort,
    resolve_heavy_model,
)
from .llm_compat import create_chat_client
from .untrusted import InjectionHit, split_injected

logger = logging.getLogger(__name__)


# =============================================================================
# ツール結果データクラス
# =============================================================================

@dataclass
class ToolResult:
    """ツール実行結果"""
    success: bool
    output: Any
    confidence_factors: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    execution_time_ms: Optional[int] = None


# =============================================================================
# ツール基底クラス
# =============================================================================

class BaseTool(ABC):
    """ツール基底クラス"""

    name: str = "base_tool"
    description: str = "Base tool"

    @abstractmethod
    def execute(self, **kwargs) -> ToolResult:
        """ツールを実行"""
        pass


# =============================================================================
# RAG検索ツール
# =============================================================================

class RAGSearchTool(BaseTool):
    """RAG検索ツール（Qdrant）"""

    name = "rag_search"
    description = "ベクトルDBから関連情報を検索"

    def __init__(
        self,
        config: Optional[GraceConfig] = None,
        qdrant_url: Optional[str] = None
    ):
        self.config = config or get_config()
        self.qdrant_url = qdrant_url or self.config.qdrant.url
        self._client: Optional[QdrantClient] = None
        # 直前の execute() で、上位 N 件に切る前の候補（近さの順）。
        # 検索だけの評価（scripts/eval_retrieval.py）が「候補には入ったが上位 N 件から落ちた」を数えるために読む。
        # ⚠️ 本番の処理はこれを読まない（並行して呼ばれると上書きされるため、評価専用）。
        self.last_candidates: List[Dict[str, Any]] = []

        # KeywordExtractorの初期化
        try:
            self.keyword_extractor = KeywordExtractor(prefer_mecab=True)
            logger.info("RAGSearchTool: KeywordExtractor initialized")
        except Exception as e:
            logger.warning(f"RAGSearchTool: Failed to initialize KeywordExtractor: {e}")
            self.keyword_extractor = None

    @property
    def client(self) -> QdrantClient:
        """Qdrantクライアントを取得（遅延初期化）"""
        if self._client is None:
            self._client = QdrantClient(url=self.qdrant_url)
        return self._client

    def execute(
        self,
        query: str,
        collection: Optional[str] = None,
        limit: Optional[int] = None,
        score_threshold: Optional[float] = None,
        allowed_collections: Optional[List[str]] = None,
        **kwargs
    ) -> ToolResult:
        """
        RAG検索を実行（Legacy Proven Logic委譲版 + 独自キーワードフィルタリング + 自動コレクションフォールバック）

        Args:
            query: 検索クエリ
            collection: 検索対象コレクション（指定がない場合や、指定したコレクションで結果がない場合は自動的に他を試行）
            limit: 取得件数上限
            score_threshold: スコア閾値
            allowed_collections: 検索を許可するコレクションの許可リスト
                （None なら config.qdrant.allowed_collections を使用。空=制限なし。
                明示指定・フォールバック連鎖を含む全候補に適用され、業界プロファイル等の
                検索スコープ制限に使う）

        Returns:
            ToolResult: 検索結果
        """
        import time

        from agent_tools import (
            COSINE_SIMILARITY_THRESHOLD,
            AgentConfig,
            search_rag_knowledge_base_structured,
        )

        start_time = time.time()
        self.last_candidates = []

        # --- 重要単語抽出 (Regex Logic) ---
        required_keywords = []  # ★ 空で初期化しておく
        # kanji_katakana_pattern = r'^[\u4e00-\u9fff\u30a0-\u30ffー]+$'
        # kanji_katakana_extract_pattern = r'[\u4e00-\u9fff\u30a0-\u30ffー]{2,}'
        #
        # tokens = query.split()
        # required_keywords = [t for t in tokens if re.match(kanji_katakana_pattern, t)]
        # extracted = re.findall(kanji_katakana_extract_pattern, query)
        # required_keywords.extend(extracted)
        # required_keywords = list(set(required_keywords))
        
        if required_keywords:
            logger.info(f"RAGSearchTool: Required keywords for filtering: {required_keywords}")

        # --- 検索対象コレクションの決定（優先順位リスト） ---
        # Planner も同じ一覧を LLM 計画のプロンプトに出す（`search_candidates` を共用）。
        search_candidates = self.search_candidates(collection, allowed_collections)
        if search_candidates is None:
            # ⚠️ Qdrant に繋がらないときは、ここで**即失敗**にする。
            #
            # 以前は既定の候補（優先順位リスト）へ倒れて検索を続け、クエリの
            # Embedding（Gemini API）と Sparse モデルの読み込み（初回は 500MB 超の
            # ダウンロード）を済ませたうえで、候補コレクションの数だけ接続エラーを
            # 繰り返していた（実測 2026-09-29: 約 4 秒の無駄）。どうせ全部失敗するので、
            # 何もせず失敗を返し、executor の fallback（Web 検索）へ進ませる。
            from qdrant_client_wrapper import QDRANT_START_HINT

            msg = (
                f"Qdrant に接続できません（{self.qdrant_url}）。"
                f"起動: {QDRANT_START_HINT}"
            )
            return ToolResult(
                success=False,
                output=[],
                error=msg,
                confidence_factors={"result_count": 0, "avg_score": 0.0, "message": msg},
                execution_time_ms=int((time.time() - start_time) * 1000),
            )

        if not search_candidates:
            # 業界のコレクションが Qdrant に 1 つも無い（P-09）。業界の外は探さない
            msg = "検索できるコレクションがありません（業界のナレッジが Qdrant に無い）"
            return ToolResult(
                success=False,
                output=[],
                error=msg,
                confidence_factors={
                    "result_count": 0, "avg_score": 0.0, "message": msg, "scope_missing": True,
                },
                execution_time_ms=int((time.time() - start_time) * 1000),
            )

        logger.info(f"RAGSearchTool: Search candidates: {search_candidates}")

        # ⚠️ クエリベクトルは 1 回だけ作って全コレクションで使い回す。
        query_vector, sparse_vector = self._embed_query_once(query, search_candidates)
        precomputed: Dict[str, Any] = {}
        if query_vector is not None:
            precomputed["precomputed_query_vector"] = query_vector
        if sparse_vector is not None:
            precomputed["precomputed_sparse_vector"] = sparse_vector

        final_results = []
        used_collection = None
        # 一次閾値に届いたコレクションごとの結果（検索順）。全部を検索してから混ぜる
        primary_hits: List[tuple] = []
        # 緩和閾値でしか拾えなかった結果の保留先（後続に一次ヒットが無い場合のみ採用）
        # ⚠️ 保留するのは **最も Top スコアが高い 1 コレクション**。検索順ではない。
        fallback_results: List[Dict[str, Any]] = []
        fallback_collection = None
        fallback_top_score = 0.0

        # --- コレクションを順次検索（⚠️ 一次ヒットがあっても途中でやめない） ---
        for target_collection in search_candidates:
            logger.info(f"RAG search (Native): query='{query[:50]}...', collection={target_collection}")
            logger.info(f"🔍 Searching collection: {target_collection}")
            
            try:
                # 検索実行
                results = search_rag_knowledge_base_structured(
                    query, target_collection, **precomputed
                )
                
                # エラーまたはメッセージのみの場合はスキップ
                if isinstance(results, str):
                    logger.debug(f"Search in {target_collection} returned message: {results}")
                    continue
                
                if not isinstance(results, list) or not results:
                    continue

                # --- 独自キーワードフィルタリング ---
                # if required_keywords:
                #     initial_count = len(results)
                #     filtered_results = []
                #     for res in results:
                #         payload = res.get("payload", {})
                #         content = (str(payload.get("question", "")) + " " +
                #                    str(payload.get("answer", "")) + " " +
                #                    str(payload.get("content", "")))
                #
                #         if any(kw in content for kw in required_keywords):
                #             filtered_results.append(res)
                #
                #     results = filtered_results
                #     logger.info(f"RAGSearchTool: Filtered results {initial_count} -> {len(results)} (Collection: {target_collection})")

                # --- 採用判定 ---
                #
                # 下位モジュールは出典不足時に緩和閾値（0.5）まで下げて結果を返す
                # （P-04）。「一次閾値に届く結果を含むコレクション」だけを本採用の候補にし、
                # 緩和のみの結果は**フォールバック候補として保留**する。
                # 実測: gov で wikipedia が緩和 3 件（著作権・インドネシア等の無関係
                # 文書）を返して break し、正解のある gov_faq_anthropic（0.80）が
                # 一度も検索されなかった。
                #
                # ⚠️ 一次ヒットがあっても**ここで break しない**（2026-12-17）。
                # 以前は最初に一次閾値を超えたコレクションで検索をやめていたため、
                # 後ろのコレクションにもっと近い答えがあっても検索されなかった。
                # 実測（評価 api-06）: saas_docs の料金プランの行（0.72）で止まり、
                # 答えのある saas_api の「サンドボックス環境はありますか？」が
                # 一度も検索されず、「見当たりません」→ 有人へ回った（ec の ans-10 も同じ）。
                # 全部を検索してから、一次ヒットのあるコレクションの結果を混ぜて
                # スコア順に並べ直す（下の「横断の並べ直し」）。
                if results:
                    top_score = results[0].get("score", 0.0)
                    if top_score >= COSINE_SIMILARITY_THRESHOLD:
                        primary_hits.append((target_collection, results))
                        logger.info(
                            f"Found {len(results)} valid results in {target_collection} "
                            f"(Top: {top_score:.4f})"
                        )
                        continue
                    # ⚠️ 保留するのは「いちばんマシな 1 つ」。
                    #
                    # 以前は `if not fallback_results:` で **最初に検索された
                    # コレクションだけ**を保留していたため、後続にもっと関連度の
                    # 高いコレクションがあっても捨てていた。選択基準が「関連度」
                    # ではなく「検索順」になっていた。
                    # 実測（「明日の東京の天気は？」）:
                    #   wikipedia_ja_5per      0.5375 ← 採用（最初だから）
                    #   cc_news_2per_anthropic 0.6658 ← 最高スコアなのに破棄
                    #   fineweb_edu_ja_5per    0.6058 ← 破棄
                    # 12 コレクション中の **最下位**が採用されていた。
                    if top_score > fallback_top_score:
                        fallback_results = results
                        fallback_collection = target_collection
                        fallback_top_score = top_score
                    logger.info(
                        f"緩和閾値のみの結果（Top: {top_score:.4f}）のため保留し探索を継続: "
                        f"{target_collection}"
                    )

            except Exception as e:
                logger.warning(f"Search failed for collection {target_collection}: {e}")
                continue

        # --- 横断の並べ直し ---
        # 一次ヒットのあるコレクションの結果を 1 つに混ぜ、スコアの高い順に上位
        # `RAG_SEARCH_LIMIT` 件を残す。Embedding はどのコレクションも同じモデルなので、
        # スコアはコレクションをまたいで比べられる。一次ヒットのあるコレクションでは
        # 緩和分も一緒に入る（P-04 の効果を維持）。
        if primary_hits:
            merged = [
                (r.get("score", 0.0), order, name, r)
                for order, (name, results) in enumerate(primary_hits)
                for r in results
            ]
            # 同点は検索順（= 業界プロファイルの並び）を優先する
            merged.sort(key=lambda x: (-x[0], x[1]))
            self.last_candidates = [r for _, _, _, r in merged]
            merged = merged[: AgentConfig.RAG_SEARCH_LIMIT]
            final_results = [r for _, _, _, r in merged]
            used_collections = list(dict.fromkeys(name for _, _, name, _ in merged))
            used_collection = used_collections[0]
            if len(primary_hits) > 1:
                logger.info(
                    "横断の並べ直し: "
                    + ", ".join(f"{name} {len(results)}件" for name, results in primary_hits)
                    + f" → 上位 {len(final_results)} 件（使ったコレクション: {used_collections}）"
                )
        else:
            used_collections = []

        # 一次閾値に届くコレクションが 1 つも無ければ、保留していた緩和結果を採用する
        # （P-04 の「出典ゼロを救う」意図はここで果たされる）
        #
        # ⚠️ ただし **reasoning に渡せないほど無関係な文書は、出典としても採用しない**。
        #
        # 以前はスコアがいくつでも無条件に採用していた。その結果、社内ナレッジに
        # 存在しない話題（例「明日の東京の天気は？」）でも 0.53 の無関係文書
        # （AI・インドネシア首都移転・著作権 …）が採用され、
        #   - reasoning プロンプトに 【社内】情報源 として並ぶ
        #   - 出典一覧に「社内 qa_pairs_combined_chunks.csv」が載る
        #     ＝ 社内ナレッジを根拠にしたように見える（いちばんまずい）
        #   - groundedness の検証ソースに無関係文書が混ざる
        #   - step confidence が低スコアに引きずられる（実測 0.535）
        # という実害が出ていた。
        #
        # 採用の下限は `executor.reasoning_min_rag_score` と**同じ値**にし、
        # 「推論に使えない文書は引用もしない」という不変条件にする。恣意的な新しい
        # 閾値を増やさず、2 箇所が食い違わないようにするのが狙い。
        #
        # ⚠️ getattr で読む。既存テストは `executor` を持たない config スタブを
        #    組み立てるため、属性が無いことがある。その場合はクラス既定値を使う。
        min_adopt_score = float(
            getattr(
                getattr(self.config, "executor", None),
                "reasoning_min_rag_score",
                ExecutorConfig().reasoning_min_rag_score,
            )
        )
        if not final_results and fallback_results:
            if fallback_top_score >= min_adopt_score:
                final_results = fallback_results
                self.last_candidates = list(fallback_results)
                used_collection = fallback_collection
                used_collections = [fallback_collection]
                logger.info(
                    f"一次閾値に届くコレクションが無いため緩和結果を採用: "
                    f"{len(final_results)}件 ({fallback_collection}, Top: {fallback_top_score:.4f})"
                )
            else:
                logger.info(
                    f"緩和結果も関連度が低いため不採用: 最良 {fallback_top_score:.4f} < "
                    f"{min_adopt_score}（{fallback_collection}）。"
                    "社内ナレッジに該当なしとして 0 件で返し、Web 検索へ委ねます"
                )

        # ⚠️ 「1 位が 0.98 以上なら 2 位以下を捨てる」処理（Dynamic Thresholding）は 2026-12-21 に消した（P-11）。
        # コサイン類似度で 0.98 はほとんど出ないうえ、出たときは根拠を 1 件に減らして逆効果だった。

        execution_time = int((time.time() - start_time) * 1000)

        # 結果なしの場合
        if not final_results:
            msg = "No relevant results found in any collection."
            return ToolResult(
                success=False,
                output=[],
                error=msg,
                confidence_factors={
                    "result_count": 0,
                    "avg_score": 0.0,
                    "message": msg
                },
                execution_time_ms=execution_time
            )

        # 成功時
        scores = [r.get("score", 0.0) for r in final_results]
        confidence_factors = self._calculate_confidence_factors(scores)
        
        # どのコレクションで見つかったかを記録
        confidence_factors["used_collection"] = used_collection          # 首位の結果のコレクション
        confidence_factors["used_collections"] = used_collections        # 結果に入ったすべて

        # --- [IPO LOG] PROCESS OUTPUT (RAG SEARCH) ---
        import json
        results_display = json.dumps(final_results, indent=2, ensure_ascii=False)
        # ⚠️ **`logger.info` と `print` を両方呼ばない。**
        # root logger は stdout へ出しているので、両方呼ぶとコンソールに
        # **完全に同じ JSON が 2 回**並ぶ（実測 2026-08-30 のログはこれで倍に
        # 膨れており、原因調査のときに読みづらかった）。
        logger.info(
            f"\n{'='*20} [RAG SEARCH IPO: OUTPUT] {'='*20}"
            f"\nCollection: {', '.join(used_collections)}\n{results_display}\n{'='*60}"
        )

        return ToolResult(
            success=True,
            output=final_results,
            confidence_factors=confidence_factors,
            execution_time_ms=execution_time
        )

    # 有効コレクション（次元一致・実体あり）のプロセス内キャッシュ。
    # キーは "<qdrant_url>@<embedding_dim>"。RAGSearchTool はクエリ毎・リプラン毎に
    # 再生成されるため、インスタンス単位ではなくクラス単位でキャッシュする。
    _VALID_COLLECTIONS_CACHE: Dict[str, List[str]] = {}

    def _collection_dense_dim(self, name: str) -> Optional[int]:
        """指定コレクションの密ベクトル次元を返す（取得不可なら None）。

        無名ベクトル（VectorParams）・名前付きベクトル（dict）双方に対応する。
        """
        try:
            info = self.client.get_collection(name)
            vectors = info.config.params.vectors
            if vectors is None:
                return None
            size = getattr(vectors, "size", None)
            if size is not None:
                return int(size)
            if isinstance(vectors, dict):
                for v in vectors.values():
                    s = getattr(v, "size", None)
                    if s is not None:
                        return int(s)
            return None
        except Exception as e:
            logger.warning(f"RAGSearchTool: get_collection('{name}') failed: {e}")
            return None

    def search_candidates(
        self,
        collection: Optional[str] = None,
        allowed_collections: Optional[List[str]] = None,
    ) -> Optional[List[str]]:
        """`execute` が検索するコレクションを、検索する順に返す（検索はしない）。

        1. `collection`（明示指定）を先頭に置く
        2. Qdrant の検索可能なコレクション（次元一致・実体あり。`_get_all_collections_dynamic`）
           を後ろに足す。`restrict_to_collection` のときは足さない
        3. 許可リスト（`allowed_collections`。None なら `config.qdrant.allowed_collections`）で絞る
        4. 除外リストを当てる。ただし 1 と 3 で名指しされたものは落とさない

        Planner（`_get_available_collections`）も LLM 計画のプロンプトに出す一覧として
        これを使う。⚠️ 2 か所で別々に組み立てると、**検索されないコレクション**
        （除外対象・次元違い）を LLM に見せてしまう（2026-10-15 に実際に起きていた）。

        Returns:
            コレクション名のリスト。Qdrant に繋がらなければ None
        """
        candidates: List[str] = []
        if collection:
            candidates.append(collection)

        if self.config.qdrant.restrict_to_collection:
            # 単一コレクション固定モード: 全コレクション横断のフォールバックを行わない。
            # 明示指定が無い場合は config.qdrant.collection_name を使う。
            if not candidates:
                candidates.append(self.config.qdrant.collection_name)
            logger.info(
                f"RAGSearchTool: restrict_to_collection=ON → 単一検索: {candidates}"
            )
        else:
            # フォールバック用のコレクションを追加（重複排除・動的取得）
            # Qdrantから全コレクションを取得し、優先順位リストに従ってソート
            dynamic_collections = self._get_all_collections_dynamic()
            if dynamic_collections is None:
                return None
            candidates = self._drop_unsearchable_named(candidates, dynamic_collections)
            for c in dynamic_collections:
                if c not in candidates:
                    candidates.append(c)

        # --- 許可リスト（業界プロファイル等）による検索スコープ制限 ---
        allowed = (
            allowed_collections if allowed_collections is not None
            else self.config.qdrant.allowed_collections
        )
        candidates = self._apply_allowed_collections(candidates, allowed)
        # 明示指定（collection 引数・業界プロファイルの許可リスト）は除外しない。
        # 落とすのは動的取得された横断候補だけ。
        #
        # ⚠️ 許可リスト側も保護対象に含める。以前は `collection` 引数だけを
        #    保護していたため、docstring の「業界プロファイルの
        #    allowed_collections で名指しされたコレクションは落とさない」が
        #    **実装されていなかった**（gov プロファイルが明示的に許可している
        #    wikipedia_ja が黙って落ちる状態だった）。
        protected = [c for c in candidates
                     if any(keyword in c for keyword in (allowed or []))]
        if collection:
            protected.append(collection)
        return self._apply_excluded_collections(candidates, protected=protected)

    @staticmethod
    def _drop_unsearchable_named(named: List[str], searchable: List[str]) -> List[str]:
        """名指し（`collection` 引数）のうち、いま検索できないものを外す。

        ⚠️ 名指しの中身は、実行メモリの推測（`Planner._prioritized_collection`）や
        LLM 計画・リプランが書いたコレクション名である。メモリは過去の実績から推すので、
        **後で消したコレクション**も推し続ける。横断候補（`searchable`）は Qdrant に実在し
        次元が合い空でないものだけなのに、名指しはこの確認を通っていなかったため、
        消えたコレクションを毎回検索して `RAGツールエラー`（ERROR とトレースバック）を出していた
        （実測 2026-11-03: `saas_docs_anthropic`。E2E は API エラーとして落ちる）。

        `restrict_to_collection`（1 つに固定）はここを通らない（運用者の明示指定なので、
        無ければ検索時のエラーで知らせる）。
        """
        kept = [c for c in named if c in searchable]
        dropped = [c for c in named if c not in searchable]
        if dropped:
            logger.warning(
                f"RAGSearchTool: 指定のコレクション {dropped} は検索できない"
                "（Qdrant に無い・次元違い・空）ため外し、残りの候補で検索します"
            )
        return kept

    def _get_all_collections_dynamic(self) -> Optional[List[str]]:
        """Qdrantから検索可能なコレクションを取得し、優先順位付けして返す。

        embedding次元と一致し、かつ実体（points>0）があるコレクションだけを採用する。
        これにより、次元不一致（例: 768次元コレクションへ3072次元クエリ）による
        毎回の 400 Bad Request や、空コレクションへの無駄な検索を排除する。
        結果はプロセス内にキャッシュし、ステップ毎の re-scan を避ける。
        """
        embed_dim = getattr(self.config.embedding, "dimensions", None)
        cache_key = f"{self.qdrant_url}@{embed_dim}"
        cached = RAGSearchTool._VALID_COLLECTIONS_CACHE.get(cache_key)
        if cached is not None:
            return list(cached)

        try:
            collections_response = self.client.get_collections()
            all_collections = [c.name for c in collections_response.collections]

            valid_collections: List[str] = []
            skipped: List[str] = []
            for name in all_collections:
                dim = self._collection_dense_dim(name)
                # 次元が取得でき、embedding次元と不一致なら除外
                if embed_dim is not None and dim is not None and dim != embed_dim:
                    skipped.append(f"{name}(dim={dim})")
                    continue
                # 実体が無い（空）コレクションは除外
                try:
                    count = self.client.count(name, exact=False).count
                    if count == 0:
                        skipped.append(f"{name}(empty)")
                        continue
                except Exception:
                    # count に失敗しても検索候補としては残す
                    pass
                valid_collections.append(name)

            if skipped:
                logger.info(f"RAGSearchTool: 検索対象外コレクション（次元不一致/空）: {skipped}")

            # 優先順位: priority_listのキーワードを部分一致でソート
            priority_list = self.config.qdrant.search_priority
            sorted_collections: List[str] = []
            for keyword in priority_list:
                for c in valid_collections:
                    if keyword in c and c not in sorted_collections:
                        sorted_collections.append(c)
            for c in valid_collections:
                if c not in sorted_collections:
                    sorted_collections.append(c)

            RAGSearchTool._VALID_COLLECTIONS_CACHE[cache_key] = list(sorted_collections)
            logger.info(f"RAGSearchTool: 有効コレクション一覧（次元={embed_dim}）: {sorted_collections}")
            return sorted_collections

        except Exception as e:
            from qdrant_client_wrapper import QDRANT_START_HINT, is_qdrant_unreachable

            if is_qdrant_unreachable(e):
                # サーバ未起動。トレースバックは情報が無いので 1 行にする
                logger.error(
                    f"RAGSearchTool: Qdrant に接続できません（{self.qdrant_url}: {e}）。"
                    f"起動: {QDRANT_START_HINT}"
                )
                # 呼び出し側（execute）が即失敗にできるよう None で知らせる。
                # 既定の候補へ倒れて検索を続けても、全コレクションで接続エラーになるだけ。
                return None
            else:
                logger.error(f"Failed to get collections dynamically: {e}", exc_info=True)
            return [c for c in self.config.qdrant.search_priority if "_768" not in c]

    @classmethod
    def clear_collections_cache(cls) -> None:
        """有効コレクションのキャッシュをクリアする（テスト・再登録後用）。"""
        cls._VALID_COLLECTIONS_CACHE.clear()

    def _embed_query_once(self, query: str, collections: List[str]) -> tuple:
        """クエリの dense / sparse ベクトルを 1 回だけ作って返す。

        ⚠️ **同じクエリを何度も埋め込まない。**

        `search_rag_knowledge_base_structured` は `precomputed_*` を渡さないと
        呼び出しごとにクエリを埋め込み直す。ここは全コレクションを順に舐める
        ループなので、**1 質問あたりコレクション数ぶんの Embedding API 呼び出し**が
        発生していた。実測（2026-08-17 11:41 / 7 コレクション）:

            11:41:47→11:41:51  batchEmbedContents ×7（同一クエリ）  約 4 秒

        クエリベクトルはコレクションに依存しないので、結果は 7 回とも同じ。
        外部 API（Gemini）なので待ち時間だけでなく課金にも効く。

        失敗しても検索自体は止めない。None を返せば下位が従来どおり
        コレクションごとに埋め込む（＝この最適化が無い状態へ戻るだけ）。

        sparse は、検索先に sparse を持つコレクションがあるときだけ作る（M-8）。
        無ければ下位（`search_rag_knowledge_base_structured`）も作らない。

        Returns:
            (dense_vector, sparse_vector) — 作らなかった・作れなかった側は None
        """
        if len(collections) <= 1:
            # 1 コレクションなら下位に任せた方が経路が単純（挙動は同じ）
            return None, None

        dense = None
        sparse = None
        try:
            from qdrant_client_wrapper import embed_query
            dense = embed_query(query)
        except Exception as e:
            logger.warning(
                f"クエリの事前埋め込みに失敗しました（コレクションごとに再計算します）: {e}"
            )
            return None, None

        try:
            from qdrant_client_wrapper import (
                collection_has_sparse,
                embed_sparse_query_unified,
            )
            if any(collection_has_sparse(name) for name in collections):
                sparse = embed_sparse_query_unified(query)
        except Exception as e:
            # sparse は任意。使えなければ dense 検索へ倒れる（従来どおり）
            logger.debug(f"Sparse クエリベクトルの事前計算をスキップ: {e}")

        logger.info(
            f"クエリベクトルを 1 回だけ計算し {len(collections)} コレクションで再利用します "
            f"(dense={'あり' if dense else 'なし'}, sparse={'あり' if sparse else 'なし'})"
        )
        return dense, sparse

    def _apply_excluded_collections(
        self, candidates: List[str], protected: Optional[List[str]] = None
    ) -> List[str]:
        """汎用コーパスを横断検索から外す（部分一致）。

        ⚠️ **なぜ許可リストでは足りないのか。**

        `allowed_collections` は業界プロファイル（gov/saas/ec）を指定したときに
        しか注入されない。業界指定なしの「基本版」パイプラインでは空のままなので、
        Qdrant にあるコレクションが**全部**横断検索の対象になる。

        汎用コーパス（Wikipedia / ニュース / Web クロール）は業務ナレッジでは
        ないのに、話題の幅が広いぶん**どんな質問にも 0.5〜0.6 台で当たる**。
        実測「明日の東京の天気は？」では:

            wikipedia_ja_5per      0.5375
            cc_news_2per_anthropic 0.6658
            fineweb_edu_ja_5per    0.6058

        が上位を占め、AI・インドネシア首都移転・著作権といった無関係文書が
        「社内ナレッジ」として reasoning プロンプトと出典一覧に載っていた。

        ⚠️ **明示指定は尊重する。** `collection` 引数や業界プロファイルの
        `allowed_collections` で名指しされたコレクションは、除外リストに
        当たっても落とさない（評価用に汎用コーパスを直接指定できる）。
        ここで落とすのは「動的取得された横断候補」だけである。
        保護対象は呼び出し側が `protected` で渡す。

        ⚠️ **メモリの推測は「明示指定」ではない。** `PlanStep.collection` には
        実行メモリが学習した優先コレクションも入るため、ここでは区別が付かない。
        除外対象がメモリ経由で復活しないよう、**Planner 側**（`_is_excluded`）で
        先に落としている。

        全件除外になる場合はフィルタを適用しない（コレクション構成が想定と
        違う環境で検索が丸ごと死なないようにするため。警告ログを出す）。
        """
        excluded = getattr(self.config.qdrant, "excluded_collections", None) or []
        if not excluded:
            return candidates

        keep_always = set(protected or ())
        kept = [
            c for c in candidates
            if c in keep_always or not any(keyword in c for keyword in excluded)
        ]
        dropped = [c for c in candidates if c not in kept]
        if not kept:
            logger.warning(
                f"RAGSearchTool: excluded_collections={excluded} が全候補に一致した"
                "ため除外を適用しません（コレクション構成を確認してください）"
            )
            return candidates
        if dropped:
            logger.info(f"RAGSearchTool: 汎用コーパスを除外: {dropped}")
        return kept

    @staticmethod
    def _apply_allowed_collections(
        candidates: List[str], allowed: List[str]
    ) -> List[str]:
        """許可リストで検索候補を絞る（業界プロファイル等の検索スコープ制限）。

        一致判定は `search_priority` と同じ**部分一致（含有）**。許可キーワード
        "wikipedia_ja" は実コレクション "wikipedia_ja_5per" にも一致する
        （実環境のコレクション名はサフィックス付きが多いため、完全一致だと
        スコープ制限が意図せず素通りする）。

        allowed が空なら制限なし。

        ⚠️ **一致する候補が 1 つも無いときは、空の一覧を返す**（P-09・2026-12-21）。
        以前は、コレクション未登録の段階でもデモが動くよう制限を外して全候補を返していた。
        その結果、自治体の業界を選んでも自治体のナレッジが無ければ wikipedia などで黙って答え、
        利用者も運用者も気づけなかった。業界の外は探さず、知らせる
        （`support_agent._scope_warning()` が回答の上に警告を出す）。

        **順序は `allowed` の並び順を優先する**（P-03）。`candidates` は汎用の
        `config.qdrant.search_priority`（既定で wikipedia_ja が先頭）順に並んでおり、
        そのまま絞り込むと業界プロファイルが指定した優先順位が無視される。
        実測では gov で `[wikipedia_ja_5per, gov_laws, gov_faq]` の順になり、
        正解のある gov_faq が最後に評価されていた（プロファイル定義は
        `[gov_faq, gov_laws, wikipedia_ja]` と正しい順序を持っている）。
        許可リストは「この業界で信頼できる順」に書かれた意図的な並びなので、
        そちらを尊重する。同一の許可キーワードに複数候補が一致する場合は
        `candidates` 側の並び（＝search_priority 順）を保つ。
        """
        if not allowed:
            return candidates
        scoped: List[str] = []
        for a in allowed:
            for c in candidates:
                if (a == c or a in c) and c not in scoped:
                    scoped.append(c)
        if scoped:
            logger.info(f"RAGSearchTool: allowed_collections で検索範囲を限定: {scoped}")
            return scoped
        logger.warning(
            "RAGSearchTool: allowed_collections に一致する有効コレクションが無いため"
            f"検索しません（allowed={allowed} / candidates={candidates}）"
        )
        return []

    def _calculate_confidence_factors(self, scores: List[float]) -> Dict[str, Any]:
        """Confidence計算用の統計情報を算出"""
        if not scores:
            return {
                "result_count": 0,
                "avg_score": 0.0,
                "score_variance": 1.0,
                "max_score": 0.0,
                "min_score": 0.0
            }

        avg_score = sum(scores) / len(scores)

        # 分散計算
        if len(scores) > 1:
            variance = sum((s - avg_score) ** 2 for s in scores) / len(scores)
        else:
            variance = 0.0

        return {
            "result_count": len(scores),
            "avg_score": avg_score,
            "score_variance": variance,
            "max_score": max(scores),
            "min_score": min(scores)
        }


# =============================================================================
# 推論ツール
# =============================================================================

# --- 回答の中の金額の食い違い（grace/docs/tools.md §4.5）---
_AMOUNT = r"(?<![\d.,])(?:\d{1,3}(?:,\d{3})+|\d+)(?![\d.,]*\d)"
# 項と項のあいだの語（「円(税込)」「沖縄の追加送料」など）。演算子と数字は挟まない（括弧の中の数字は許す）
_AMOUNT_LABEL = r"(?:\([^()\n]{0,30}\)|[^\d+=×÷*/\-−–▲()\n]){0,30}"
_SUM_FORMULA = re.compile(
    rf"{_AMOUNT}{_AMOUNT_LABEL}(?:\+{_AMOUNT_LABEL}{_AMOUNT}{_AMOUNT_LABEL}){{1,20}}={_AMOUNT_LABEL}({_AMOUNT})\s*円")
_FORMULA_RESULT = re.compile(rf"={_AMOUNT_LABEL}({_AMOUNT})\s*円")
# 「合計 5,000円以上なら無料」のような条件は、答えの合計ではない
_STATED_TOTAL = re.compile(
    rf"(?:合計|総額|総計)[^\d\n。=+]{{0,15}}({_AMOUNT})\s*円(?!\s*(?:\([^()\n]*\))?\s*(?:以上|以下|未満|を?超|まで|から|より))")
_SELF_CORRECTION = re.compile(r"(?:誤り|間違い)が(?:ありました|ございました)|間違っていました|訂正(?:します|いたします|しました)")


def _to_int(number: str) -> int:
    return int(number.replace(",", ""))


def _yen_amounts(text: str) -> set[int]:
    return {_to_int(n) for n in re.findall(rf"({_AMOUNT})\s*円", unicodedata.normalize("NFKC", text))}


def find_amount_conflicts(answer: Optional[str], question: str = "", sources_text: str = "") -> List[str]:
    """回答の中の「足し算の式」と「合計◯円」の食い違い（無ければ空）。LLM は使わない。

    正しい回答を引っかけないよう、確かめるのは足し算だけの円の式。掛け算・割引・％・「万円」が
    入った式の計算と、式の無い回答は見ない。次の金額は「合計」として書かれていても正しいとみなす。

    - `question`・`sources_text` に出る金額（条件などを写したもの）
    - 式の結果に `question` の金額を足したもの（「品物代 4,000円と合わせたお支払い総額は…」）
    """
    text = unicodedata.normalize("NFKC", answer or "").replace("**", "").replace("`", "")
    lines = [re.sub(r"^\s*[-*+・]\s+", "", line) for line in text.split("\n")]

    conflicts: List[str] = []
    formula_amounts: set[int] = set()
    found_sum = False
    for line in lines:
        for m in _SUM_FORMULA.finditer(line):
            formula = m.group(0)
            # 式の手前に演算子が続いているなら、「2,000円×2 + 550円 = …」の途中から一致している
            before = re.split(r"[。、:;|「]", line[:m.start()])[-1]
            if re.search(r"[+=×÷*/\-−–▲]", before) or re.search(r"%|\d\s*[千万億]", formula):
                continue
            left = re.sub(r"\([^()]*\)", "", formula[:formula.rindex("=")])
            terms = [_to_int(n) for n in re.findall(_AMOUNT, left)]
            found_sum = True
            formula_amounts.update(terms)
            if sum(terms) != _to_int(m.group(1)):
                conflicts.append(f"式「{formula}」の計算が合いません（正しくは {sum(terms):,}円）")
    if not found_sum:
        return []

    results = {_to_int(n) for line in lines for n in _FORMULA_RESULT.findall(line)}
    asked = _yen_amounts(question)
    allowed = results | formula_amounts | asked | _yen_amounts(sources_text) | {r + a for r in results for a in asked}
    for line in lines:
        for m in _STATED_TOTAL.finditer(line):
            if _to_int(m.group(1)) not in allowed:
                expected = "、".join(f"{v:,}円" for v in sorted(results))
                conflicts.append(f"「{m.group(0)}」が、式の結果（{expected}）と合いません")
    if _SELF_CORRECTION.search(text):
        conflicts.append("回答の中で、書いた内容を訂正しています")
    return conflicts


class ReasoningTool(BaseTool):
    """LLM推論ツール"""

    name = "reasoning"
    description = "収集した情報を分析・統合して回答を生成"

    # 曜日は「今週の金曜」等の解決に要る。日本語の曜日で出す。
    _WEEKDAYS_JA = ("月", "火", "水", "木", "金", "土", "日")

    @classmethod
    def _now_text(cls, now: Optional[datetime] = None) -> str:
        """プロンプトへ埋める現在日時の文字列。

        「明日」「今週」「先月」といった相対表現を LLM が解決できるように、
        **今日の日付と明日の日付を両方**明示する。明日を計算させると誤る
        （月末・年末をまたぐケースで特に）ため、こちらで計算して渡す。
        """
        now = now or datetime.now()
        tomorrow = now + timedelta(days=1)
        return (
            f"今日は {now:%Y年%m月%d日}"
            f"（{cls._WEEKDAYS_JA[now.weekday()]}曜日）{now:%H:%M} です。\n"
            f"「明日」は {tomorrow:%Y年%m月%d日}"
            f"（{cls._WEEKDAYS_JA[tomorrow.weekday()]}曜日）を指します。\n"
            "質問に「明日」「今週」「先月」などの相対的な日付表現が含まれる場合は、"
            "上記を基準に具体的な日付へ読み替えて参照情報を解釈してください。"
        )

    # 参照情報の見出しに出す種別。回答規則 3 がこの語をそのまま使う。
    _ORIGIN_INTERNAL = "社内"
    _ORIGIN_WEB = "Web"

    @classmethod
    def _source_origin(cls, source: Dict) -> str:
        """情報源が社内ナレッジか Web かを判定する。

        ⚠️ **なぜ要るのか（実測の不具合）**

        回答規則が種別を問わず「社内ナレッジ（出典ファイル名）によると...」を
        指示していたため、LLM は指示どおり Web の内容にもこの形式を当てはめた。
        実測（「明日の東京の天気は？」）:

            Yahoo!天気によると、…確認できる情報源があります（社内ナレッジ（web_search））。

        Yahoo!天気は社内ナレッジではない。**外部 Web の内容を社内の裏付けとして
        提示する**のは、根拠の信頼性を売りにするこのシステムで最も避けたい
        壊れ方であり、groundedness でも回答ゲートでも検出できない
        （述べている内容自体は情報源に忠実なので支持率は下がらない）。

        判定は 2 段構え。`collection == "web_search"` が本来の印だが、
        経路によっては collection が落ちることがあるため、出典が URL 形式か
        でも判定する（`gates._collect_citations` と同じ規則）。
        """
        payload = source.get("payload", {}) if isinstance(source, dict) else {}
        collection = source.get("collection") or payload.get("domain") or ""
        if collection == "web_search":
            return cls._ORIGIN_WEB
        src = str(payload.get("source", "") or "")
        if src.startswith(("http://", "https://")):
            return cls._ORIGIN_WEB
        return cls._ORIGIN_INTERNAL

    def __init__(
        self,
        config: Optional[GraceConfig] = None,
        model_name: Optional[str] = None
    ):
        self.config = config or get_config()
        # M-1: 最終回答の生成は論理層。heavy_model 未設定なら llm.model と同じ。
        self.model_name = model_name or resolve_heavy_model(self.config)
        self.client = create_chat_client(self.config)

    def execute(
        self,
        query: str,
        context: Optional[str] = None,
        sources: Optional[List[Dict]] = None,
        **kwargs
    ) -> ToolResult:
        """
        LLM推論を実行

        Args:
            query: 元のクエリ
            context: 追加コンテキスト
            sources: 参照ソース（RAG検索結果など）

        Returns:
            ToolResult: 生成された回答
        """
        import time
        start_time = time.time()

        logger.info(f"Reasoning: query='{query[:50]}...'")

        try:
            # プロンプト構築
            prompt = self._build_prompt(query, context, sources)

            # --- [IPO LOG] PROCESS INPUT (GRACE REASONING) ---
            logger.info(f"\n{'='*20} [GRACE REASONING IPO: INPUT] {'='*20}\n{prompt}\n{'='*60}")

            # LLM呼び出し
            answer, token_usage = self._generate(prompt)
            answer, extra = self._rewrite_if_amounts_conflict(prompt, answer, query, sources)
            token_usage = {k: token_usage.get(k, 0) + extra.get(k, 0) for k in {**token_usage, **extra}}

            # --- [IPO LOG] PROCESS OUTPUT (GRACE REASONING) ---
            logger.info(f"\n{'='*20} [GRACE REASONING IPO: OUTPUT] {'='*20}\n{answer}\n{'='*60}")

            execution_time = int((time.time() - start_time) * 1000)

            logger.info(f"Reasoning completed: {len(answer)} chars")

            return ToolResult(
                success=True,
                output=answer,
                confidence_factors={
                    "has_sources": bool(sources),
                    "source_count": len(sources) if sources else 0,
                    "answer_length": len(answer),
                    "token_usage": token_usage
                },
                execution_time_ms=execution_time
            )

        except Exception as e:
            logger.error(f"Reasoning failed: {e}")
            return ToolResult(
                success=False,
                output=None,
                error=str(e)
            )

    def _generate(self, prompt: str) -> tuple[str, Dict[str, int]]:
        """LLM を 1 回呼び、(回答, トークン使用量) を返す。"""
        response = self.client.models.generate_content(
            model=self.model_name,
            contents=prompt,
            config={
                "temperature": self.config.llm.temperature,
                "max_output_tokens": self.config.llm.max_tokens,
                # M-1: 論理層の拡張思考（heavy_model 設定時のみ有効。既定 0=無効）
                "thinking_budget_tokens": heavy_thinking_budget(self.config),
                "effort": llm_effort(self.config, "reasoning_effort"),
            }
        )
        usage = getattr(response, "usage_metadata", None)
        if usage is None:
            return response.text, {}
        return response.text, {
            "input_tokens": getattr(usage, "prompt_token_count", 0),
            "output_tokens": getattr(usage, "candidates_token_count", 0),
        }

    def _rewrite_if_amounts_conflict(
        self, prompt: str, answer: str, query: str, sources: Optional[List[Dict]]
    ) -> tuple[str, Dict[str, int]]:
        """式と合計が食い違う回答を 1 回だけ書き直させる。(使う回答, 増えたトークン数) を返す。

        ⚠️ 実測（2026-12-19）: 「結論：合計は 5,210円」と書き始め、途中で「正しい合計は 5,760円」と
        訂正した回答がそのまま表示された。主な対策は構成ルール 2（式を先に書かせる）で、これはその備え。
        書き直しても直らない・呼び出しに失敗したときは元の回答を返し、注意書きは後段の根拠検証に任せる。
        """
        payloads = [s.get("payload", {}) for s in sources or []]
        sources_text = "\n".join(str(p.get(k) or "") for p in payloads for k in ("question", "answer", "content"))
        conflicts = find_amount_conflicts(answer, query, sources_text)
        if not conflicts:
            return answer, {}

        logger.warning(f"回答の金額が食い違うため書き直す: {conflicts}")
        try:
            rewritten, usage = self._generate(
                f"{prompt}\n\n### 【書き直し】\n次の回答は、金額が食い違っています。\n"
                + "\n".join(f"- {c}" for c in conflicts)
                + f"\n\n--- 前の回答 ---\n{answer}\n--- ここまで ---\n\n"
                "質問が求めている範囲を確かめて計算し直し、上記のルールに従って回答の全文を書き直してください。"
                "前の回答や、書き直したことには触れないでください。"
            )
        except Exception as e:
            logger.warning(f"回答の書き直しに失敗したため、元の回答を使う: {e}")
            return answer, {}
        if not rewritten or find_amount_conflicts(rewritten, query, sources_text):
            logger.warning("書き直しても金額の食い違いが残ったため、元の回答を使う")
            return answer, usage
        return rewritten, usage

    def _build_prompt(
        self,
        query: str,
        context: Optional[str],
        sources: Optional[List[Dict]]
    ) -> str:
        """
        推論用プロンプトを構築（高度化版）
        Legacy Agentの知見を活かした指示セットを使用。
        """
        prompt_parts = []

        # システム指示
        prompt_parts.append(
            "あなたは社内ドキュメント検索システムと連携した「ハイブリッド・ナレッジ・エージェント」です。\n"
            "提供された【参照情報】を元に、ユーザーの質問に対して正確で誠実な回答を生成してください。\n"
        )

        # ⚠️ **現在日時を渡す。** LLM は今日が何日かを知らないため、日付が無いと
        # 相対表現（明日・今週・先月）を解決できず、参照情報に答えがあっても
        # 取り出せない。
        #
        # 実測（「明日の東京の天気は？」）: 情報源に予報があったのに
        #   「『明日』という日付が具体的にいつを指すのかについての定義が不足
        #     しているため、確定した情報を提示することができませんでした」
        # という回答になった。groundedness は 1.00（＝言っていること自体は
        # 情報源に忠実）なので、ゲートでは弾けない。**プロンプト側の欠落**である。
        prompt_parts.append(f"\n### 【現在日時】\n{self._now_text()}\n")

        # 業務方針の追記（業界プロファイルの prompt_addendum 注入口）
        addendum = getattr(self.config.llm, "prompt_addendum", "") or ""
        if addendum:
            prompt_parts.append(f"\n### 【業務方針（遵守）】\n{addendum}\n")

        # ソース情報（RAG結果）
        if sources:
            prompt_parts.append("\n### 【参照情報】")
            for i, source in enumerate(sources, 1):
                payload = source.get("payload", {})
                score = source.get("score", 0)
                # コレクション名は source.collection、無ければ payload.domain を使う
                # （RAG 検索結果は payload に domain=コレクション名を持つ）。
                col = source.get("collection") or payload.get("domain") or "unknown"

                question = payload.get("question", "")
                answer = payload.get("answer", "")
                content = payload.get("content", "")
                src_file = payload.get("source", "unknown")

                # ⚠️ 種別（社内／Web）を情報源ごとに明示する。
                #    これが無いと、下の規則 3 に従って **Web の内容まで
                #    「社内ナレッジによると」と書かれる**（_source_origin 参照）。
                origin = self._source_origin(source)

                if origin == self._ORIGIN_WEB:
                    # ⚠️ Web のスコアは順位から作った値（1 位 = 1.00、最下位 = 0.50）で、
                    #    内容の確かさではない。「信頼度」と書くと LLM が 1 位の記事を確かな情報と
                    #    して扱う（tests/test_reasoning_web_and_duplicate_sources.py）。
                    #    本文は検索エンジンの抜粋で短く、何の記事かはタイトルにしか無いことが多い。
                    prompt_parts.append(
                        f"\n--- 情報源 {i} 【{origin}】 (検索順位のスコア: {score:.2f}。"
                        f"内容の確かさを表す値ではない) ---"
                    )
                    title = payload.get("title", "")
                    if title:
                        prompt_parts.append(f"タイトル: {title}")
                else:
                    prompt_parts.append(
                        f"\n--- 情報源 {i} 【{origin}】 (信頼度: {score:.2f}, コレクション: {col}) ---"
                    )
                if question:
                    prompt_parts.append(f"Q: {question}")
                if answer:
                    prompt_parts.append(f"A: {answer}")
                if content and not (question or answer):
                    prompt_parts.append(content[:1000])
                prompt_parts.append(f"出典: {src_file}")

        # 追加コンテキスト（他ステップの結果など）
        if context:
            prompt_parts.append(f"\n### 【補足コンテキスト】\n{context}")

        # ユーザーの質問
        prompt_parts.append(f"\n### 【ユーザーの質問】\n{query}")

        # 回答のルール
        #
        # ⚠️ 規則 3〜5 は実測の誤りをそれぞれ 1 つずつ潰すためにある。
        #    「丁寧に書け」の類ではないので、短くしようとして削らないこと。
        #    根拠は下の各コメントを参照。
        prompt_parts.append(
            "\n### 【回答の構成ルール（最重要）】\n"
            "1. **正確性と誠実さ**: 参照情報にある事実のみを述べてください。情報がない場合は「提供された情報源には見当たりませんでした」と正直に回答してください。\n"
            "2. **判明した事実を優先**: 質問に対する直接的な回答が見つかった場合は、それを最初に簡潔に述べてください。\n"
            # 合計の書き間違い対策。実測 2026-12-19: 「合計は 5,210円」と先に書いてから計算し、
            # 「正しい合計は 5,760円」と訂正した（しかも聞かれたのは品物代を除いた 1,760円）。
            # ⚠️ 「計算が要るときは」と広く書いて足したところ、計算の要らない質問で「式を先に示す必要がありますが、
            #    ここでは…」と決まりそのものが回答に漏れた（2026-12-22 の評価 hop-09）。合計を聞かれたときに絞る。
            "   - 合計の金額を答えるときだけは、足すものをすべて並べた式を先に書き、その結果を答えにしてください（例: 「A円 + B円 + C円 = D円」）。式には、質問が求めている範囲のものだけを入れます（「〜のほかに」と聞かれたら、〜の金額は式にも合計にも入れません）。\n"
            "   - それ以外の質問では、答えから書き始めてください。この決まりや、考えた過程は回答に書かないでください。\n"
            # 種別（社内/Web）の偽装対策。実測: Yahoo!天気の内容に
            # 「社内ナレッジ（web_search）によると」と書いた。
            "3. **出典の明示（種別を偽らない）**: 各情報源の見出しにある種別を必ずそのまま使ってください。\n"
            "   - 【社内】の情報源 → 「社内ナレッジ（出典ファイル名）によると...」\n"
            "   - 【Web】の情報源 → 「Web 検索結果（URL）によると...」\n"
            "   ⚠️ Web で得た情報を「社内ナレッジ」と書いてはいけません。逆も同様です。\n"
            # Web 情報源どうしの取り違え対策。実測 2 件:
            #   - 情報源 7（Yahoo）の文章に情報源 8（tenki.jp）の URL を付けた
            #   - 「webath.co.jp」という実在しないドメインを書いた
            #     （正しくは weathernews.jp）
            # どちらも「サイト名」を許したことで記憶から補う余地が生まれている。
            # URL の丸写しを求めることで、対応付けを記憶ではなく転記の作業にする。
            "4. **出典は引用元から書き写す（記憶で書かない）**: 1 つの記述には、"
            "その内容が実際に載っている情報源を 1 つだけ対応させ、"
            "その情報源の「出典:」行を**そのまま省略せずに**書き写してください。\n"
            "   ⚠️ 複数の情報源の内容を 1 つの箇条書きに混ぜないでください。\n"
            "   ⚠️ サイト名やドメインを記憶から補わないでください。"
            "「出典:」行に無い URL・ドメイン名を書くことは捏造にあたります。\n"
            # 内部番号の露出対策。実測:
            #   「明日の具体的な予報については、別の情報源（情報源7）で…」
            # 「情報源7」はこのプロンプト内部の通し番号で、回答を読む人には
            # 何のことか分からない。
            "5. **情報源番号を書かない**: 「情報源 1」「情報源 7」のような番号は"
            "こちらの内部の通し番号です。回答を読む人には見えないので、"
            "本文で参照しないでください（代わりに出典の URL やファイル名を書きます）。\n"
            "6. **丁寧な日本語**: です・ます調で、読みやすく構造化（箇条書き等）して回答してください。\n"
            "7. **捏造禁止**: あなた自身の事前知識で情報を補完したり、勝手な推測で回答を作成したりしないでください。\n"
            # 不要な断りの対策。実測 2026-12-16（saas の評価 36 問）:
            #   「業務方針では、製品バージョンの明示…が求められています」
            #   「今回は【参照情報】自体が添付されておらず…」
            # ⚠️ 「見当たりませんでした」は質問への答えが無いときには必要（④' の情報なし検知が手掛かりにして
            #    有人へ回す）。逆に増やすと、答えている回答まで ④' に掛かって有人へ回る。
            # ⚠️ 「指示の内容を書くな」とは書かない。担当範囲外の案内文を書かせる prompt_closing と矛盾する。
            "8. **不要な断りを書かない**: 「見当たりませんでした」と書くのは、"
            "質問された事柄そのものが見つからないときだけにしてください。"
            "聞かれていない項目が無いことや、「方針では…が求められています」「参照情報が渡されていません」のような"
            "指示や入力の状態は、回答を読む人に関係がないので書かないでください。\n"
            "\n上記のルールに従い、プロフェッショナルな回答を生成してください。"
        )

        # ⚠️ **「必ず書く」指示はルールの後ろに置く。**
        # 担当範囲外の断りを【業務方針】側（参照情報の手前）で渡していたとき、
        # 後段の【回答の構成ルール（最重要）】に負けてモデルが落とす事象が
        # 実測 2 回連続で起きた（2026-08-30 03:00 / 04:07）。最後に読ませる。
        closing = getattr(self.config.llm, "prompt_closing", "") or ""
        if closing:
            prompt_parts.append(f"\n### 【この回答で必ず守ること】\n{closing}\n")

        return "\n".join(prompt_parts)


# =============================================================================
# Ask User ツール（HITL用）
# =============================================================================

class AskUserTool(BaseTool):
    """ユーザーに質問するツール（HITL）"""

    name = "ask_user"
    description = "ユーザーに追加情報や確認を求める"

    # Gemini Function Calling用の定義
    FUNCTION_DECLARATION = {
        "name": "ask_user_for_clarification",
        "description": """
ユーザーに追加情報を求めるツール。
以下の場合にのみ使用:
- 質問の意図が曖昧で、複数の解釈が可能
- 必要な情報が検索で見つからない
- 矛盾する情報があり、どちらを優先すべきか不明
""",
        "parameters": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "ユーザーへの質問文（明確かつ簡潔に）"
                },
                "reason": {
                    "type": "string",
                    "description": "なぜこの質問が必要か（ユーザーに表示）"
                },
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "選択肢がある場合のリスト（任意）"
                },
                "urgency": {
                    "type": "string",
                    "enum": ["blocking", "optional"],
                    "description": "blocking: 回答がないと進めない, optional: 推測で進めることも可能"
                }
            },
            "required": ["question", "reason", "urgency"]
        }
    }

    def execute(
        self,
        question: str,
        reason: str,
        urgency: str = "blocking",
        options: Optional[List[str]] = None,
        **kwargs
    ) -> ToolResult:
        """
        ユーザーに質問（実際のUIとの連携はExecutorで行う）

        Args:
            question: ユーザーへの質問
            reason: 質問の理由
            urgency: 緊急度（blocking/optional）
            options: 選択肢リスト

        Returns:
            ToolResult: 質問情報（回答はExecutorで処理）
        """
        logger.info(f"Ask user: {question} (urgency={urgency})")

        return ToolResult(
            success=True,
            output={
                "question": question,
                "reason": reason,
                "urgency": urgency,
                "options": options,
                "awaiting_response": True
            },
            confidence_factors={
                "requires_user_input": True,
                "urgency": urgency
            }
        )


# =============================================================================
# Web検索ツール
# =============================================================================

_JSON_ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")


def _mask_secret(text: str, secret: str) -> str:
    """ログ・例外メッセージから API キーを伏せる。

    ⚠️ **requests の例外メッセージにはリクエスト URL がそのまま入る。**
    SerpAPI はキーをクエリパラメータで受け取るため、`raise_for_status()` が
    投げた HTTPError をそのままログへ出すと **API キーが平文で残る**
    （実測 2026-08-29: 実行ログに `api_key=...` がフルで出力されていた）。
    ログは共有・貼り付けされるものなので、出口で必ず伏せる。
    """
    if not secret or not text:
        return text
    return text.replace(secret, "***")


def _unescape_json_escapes(text: str) -> str:
    r"""文字列に残った `\uXXXX` 形式のエスケープを実文字へ戻す。

    ## なぜ必要か（実測 2026-08-17 16:17）

    検索結果の URL が**エスケープされたまま**引用一覧と reasoning プロンプトに
    載っていた。

        https://www.toshin.com/weather/detail?id=56682
        https://tenki.jp/.../yoho_detail.html?code=130010&lang=jp

    `=` は `=`、`&` は `&`。この URL はそのままではリンクとして開けず、
    LLM へ渡す【参照情報】の出典表示にも壊れた文字列が入る。

    `requests.json()` は正しい JSON エスケープを復号するので、ここまで literal で
    残るのは**上流（SerpAPI が返す link 値）が二重エスケープされている**ため。
    上流の癖に依存せず境界で正規化する。

    ⚠️ `codecs.decode(text, "unicode_escape")` は使わない。あれは latin-1 経由の
    復号なので**日本語（タイトル・スニペット）を壊す**。`\uXXXX` の並びだけを
    対象にする。

    サロゲート（D800–DFFF）は単独では不正な文字になり後段のエンコードを壊すので
    literal のまま残す（URL に現れることはない）。
    """
    if not text or "\\u" not in text:
        return text

    def _replace(match: "re.Match[str]") -> str:
        code = int(match.group(1), 16)
        if 0xD800 <= code <= 0xDFFF:
            return match.group(0)
        return chr(code)

    return _JSON_ESCAPE_RE.sub(_replace, text)


def _url_host(url: str) -> str:
    """URL からホスト名（小文字・ポート除去）を取り出す。取れなければ空文字。"""
    if not url:
        return ""
    try:
        from urllib.parse import urlparse
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


class WebSearchTool(BaseTool):
    """Web検索ツール（SerpAPI / DuckDuckGo / Google CSE 切り替え対応）"""

    name = "web_search"
    description = "Web検索で最新情報を取得"

    def __init__(self, config: Optional[GraceConfig] = None):
        self.config = config or get_config()
        self.backend = self.config.web_search.backend
        self.num_results = self.config.web_search.num_results
        self.language = self.config.web_search.language
        self.timeout = self.config.web_search.timeout
        self.max_retries = max(1, int(getattr(self.config.web_search, "max_retries", 3)))
        self.retry_backoff = float(getattr(self.config.web_search, "retry_backoff_seconds", 2.0))
        self.fallback_backend = getattr(self.config.web_search, "fallback_backend", "")
        # 怪しい文があって使わなかった結果（ツールは 1 リクエストごとに作るので、ほかと混ざらない）
        self.injection_hits: List[InjectionHit] = []
        logger.info(f"WebSearchTool initialized: backend={self.backend}"
                    f" (timeout={self.timeout}s, retries={self.max_retries},"
                    f" fallback={self.fallback_backend or 'なし'})")

    def _search_with_backend(self, backend: str, query: str,
                             num_results: int, language: str) -> list:
        """指定バックエンドで検索を実行する（execute からのディスパッチ）。"""
        if backend == "duckduckgo":
            return self._search_ddg(query, num_results, language)
        if backend == "google_cse":
            return self._search_google(query, num_results, language)
        if backend == "serpapi":
            return self._search_serpapi(query, num_results, language)
        raise ValueError(f"Unknown web search backend: {backend}")

    def execute(
        self,
        query: str,
        num_results: Optional[int] = None,
        language: Optional[str] = None,
        **kwargs
    ) -> ToolResult:
        """
        Web検索を実行

        Args:
            query: 検索クエリ
            num_results: 取得件数（デフォルト: configの値）
            language: 検索言語（デフォルト: configの値）

        Returns:
            ToolResult: rag_search互換形式の検索結果
        """
        import time
        start_time = time.time()

        num = num_results or self.num_results
        lang = language or self.language

        logger.info(f"WebSearch: query='{query[:50]}...', backend={self.backend}, num={num}")

        # 主バックエンド → （失敗/0件なら）フォールバックの順で試行する。
        # タイムアウト等で検索が空振りすると下流で「情報なし回答」が生成され
        # ④' ゲートの誤エスカレにつながるため、ここで粘る（saas 500エラー報告対策）。
        backends = [self.backend]
        if self.fallback_backend and self.fallback_backend != self.backend:
            backends.append(self.fallback_backend)

        raw_results: list = []
        used_backend = self.backend
        last_error: Optional[Exception] = None
        try:
            for i, backend in enumerate(backends):
                try:
                    raw_results = self._search_with_backend(backend, query, num, lang)
                except Exception as e:
                    last_error = e
                    logger.warning(f"web_search backend '{backend}' failed: {e}")
                    raw_results = []
                if raw_results:
                    used_backend = backend
                    last_error = None
                    break
                if i + 1 < len(backends):
                    msg = (f"  [web] バックエンド '{backend}' が失敗/0件 → "
                           f"フォールバック '{backends[i + 1]}' で再試行")
                    logger.warning(msg.strip())
            if last_error is not None:
                raise last_error

            # rag_search互換フォーマットに変換
            formatted = self._parse_to_rag_format(raw_results, num, used_backend)
            # AI への命令が書かれた結果は使わない。Web 検索の経路はすべてここを通る。
            formatted, hits = split_injected(formatted)
            for hit in hits:
                logger.warning(f"[security] Web の結果を使いません（{hit.kind}）: {hit.describe()}")
            self.injection_hits.extend(hits)
            execution_time = int((time.time() - start_time) * 1000)

            if not formatted:
                msg = f"Web検索結果が見つかりませんでした: '{query}'"
                logger.warning(msg)
                return ToolResult(
                    success=False,
                    output=[],
                    error=msg,
                    confidence_factors={"result_count": 0, "search_engine": used_backend},
                    execution_time_ms=execution_time
                )

            scores = [r["score"] for r in formatted]
            confidence_factors = self._calculate_confidence_factors(scores, used_backend)

            # --- [IPO LOG] PROCESS OUTPUT (WEB SEARCH) ---
            import json
            results_display = json.dumps(formatted, indent=2, ensure_ascii=False)
            log_output = (
                f"\n{'='*20} [WEB SEARCH IPO: OUTPUT] {'='*20}"
                f"\nBackend: {used_backend}"
                f"\nQuery: {query}"
                f"\n{results_display}"
                f"\n{'='*60}"
            )
            logger.info(log_output)   # print と併用しない（root logger が stdout へ出す）

            return ToolResult(
                success=True,
                output=formatted,
                confidence_factors=confidence_factors,
                execution_time_ms=execution_time
            )

        except Exception as e:
            execution_time = int((time.time() - start_time) * 1000)
            error_msg = f"Web検索エラー ({self.backend}): {e}"
            logger.error(error_msg, exc_info=True)
            return ToolResult(
                success=False,
                output=None,
                error=error_msg,
                execution_time_ms=execution_time
            )

    def _search_ddg(self, query: str, num_results: int, language: str) -> list:
        """DDGS メタ検索バックエンド（主バックエンドが落ちたときの受け皿）。

        ⚠️ **パッケージは `duckduckgo_search` から `ddgs` へ改名されている。**
        旧名は 8.1.1 が最終リリースで更新が止まっており、実測 2026-08-29 では
        検索先から HTTP 200 を受け取りながら **0 件**しか解析できていなかった
        （＝SerpAPI が 500 で落ちたときの受け皿が、実は機能していなかった）。

        新パッケージを優先し、未導入の環境（pyproject を反映していない venv）
        でだけ旧名へ落ちる。戻り値のキー（title / href / body）は同じなので
        `_parse_to_rag_format` 側は変更不要。
        """
        try:
            from ddgs import DDGS
            package = "ddgs"
        except ImportError:
            # 旧環境向けの保険（isort は except 節の import を並べ替えられない）
            from duckduckgo_search import DDGS  # noqa: I001

            package = "duckduckgo_search(旧名・更新停止)"

        region = "jp-jp" if language == "ja" else "wt-wt"
        logger.info(f"DDG search: query='{query}', region={region}, "
                    f"max_results={num_results}, package={package}")

        with DDGS(timeout=self.timeout) as ddgs:
            results = list(ddgs.text(query, region=region, max_results=num_results))

        if not results:
            # ⚠️ 0 件は「見つからなかった」とは限らない。ライブラリが解析に
            # 失敗しても 0 件になる（実測 2026-08-29 の旧パッケージがそれ）。
            # 下流では「情報なし」→ 誤エスカレにつながるので、ここで見えるようにする。
            logger.warning(f"DDG search returned 0 results (package={package})")
        else:
            logger.info(f"DDG search returned {len(results)} results")
        return results

    def _search_google(self, query: str, num_results: int, language: str) -> list:
        """Google CSE検索バックエンド"""
        import os

        import requests

        api_key = (
            os.environ.get("GOOGLE_CSE_API_KEY", "")
            or self.config.web_search.google_cse_api_key
        )
        engine_id = (
            os.environ.get("GOOGLE_CSE_ENGINE_ID", "")
            or self.config.web_search.google_cse_engine_id
        )

        if not api_key or not engine_id:
            raise ValueError(
                "Google CSEの設定が不足しています。"
                "GOOGLE_CSE_API_KEY と GOOGLE_CSE_ENGINE_ID を設定してください"
            )

        resp = requests.get(
            "https://www.googleapis.com/customsearch/v1",
            params={
                "key": api_key,
                "cx": engine_id,
                "q": query,
                "lr": f"lang_{language}",
                "num": num_results,
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json().get("items", [])

    def _search_serpapi(self, query: str, num_results: int, language: str) -> list:
        """SerpAPI検索バックエンド（設定可能なリトライ付き）。

        タイムアウト（Connect/Read）と 5xx（サーバー側一時エラー）をリトライ対象と
        する。待機は retry_backoff_seconds × 試行回数の線形バックオフ。
        4xx（キー不正・クォータ超過等）は再試行しても解消しないため即時に送出する。
        """
        import os
        import time as _time

        import requests

        api_key = (
            os.environ.get("SERPAPI_KEY", "")
            or self.config.web_search.serpapi_api_key
        )

        if not api_key:
            raise ValueError(
                "SerpAPIの設定が不足しています。"
                "SERPAPI_KEY 環境変数を設定してください"
            )

        logger.info(f"SerpAPI search: query='{query}', num={num_results}, lang={language}")

        params = {
            "api_key": api_key,
            "q": query,
            "hl": language,
            "gl": "jp" if language == "ja" else "us",
            "num": num_results,
        }

        for attempt in range(self.max_retries):
            try:
                resp = requests.get(
                    "https://serpapi.com/search.json",
                    params=params,
                    timeout=self.timeout,
                )
                if resp.status_code >= 400:
                    # ⚠️ **SerpAPI は失敗時も本文に理由を返す**（`{"error": "..."}`）。
                    # `raise_for_status()` はステータス行しか持たないので、本文を
                    # 捨てると「500 Server Error」としか分からないログになる
                    # （実測 2026-08-29: 3 回連続で 500。理由が一切残らず、
                    # 一時障害なのかパラメータの問題なのか切り分けできなかった）。
                    body = _mask_secret(" ".join(resp.text[:300].split()), api_key)
                    logger.error(f"SerpAPI HTTP {resp.status_code} body: {body}")
                if resp.status_code >= 500:
                    resp.raise_for_status()  # 5xx はリトライ対象（下の except へ）
                resp.raise_for_status()      # 4xx は即時送出（リトライしない）
                data = resp.json()

                results = data.get("organic_results", [])
                logger.info(f"SerpAPI search returned {len(results)} results")
                return results

            except (requests.exceptions.Timeout,
                    requests.exceptions.ConnectionError) as e:
                if attempt < self.max_retries - 1:
                    wait = self.retry_backoff * (attempt + 1)
                    logger.warning(f"SerpAPI {type(e).__name__} "
                                   f"(attempt {attempt + 1}/{self.max_retries}), "
                                   f"retrying in {wait}s...")
                    _time.sleep(wait)
                else:
                    raise
            except requests.exceptions.HTTPError as e:
                status = e.response.status_code if e.response is not None else 0
                if status >= 500 and attempt < self.max_retries - 1:
                    wait = self.retry_backoff * (attempt + 1)
                    logger.warning(f"SerpAPI HTTP {status} "
                                   f"(attempt {attempt + 1}/{self.max_retries}), "
                                   f"retrying in {wait}s...")
                    _time.sleep(wait)
                else:
                    # ⚠️ **元の例外をそのまま投げない。** メッセージに URL が入り、
                    # クエリパラメータの API キーが上位のログ（`exc_info=True`）へ
                    # 平文で流れる。`from None` で元の連鎖ごと断ち切る。
                    raise requests.exceptions.HTTPError(
                        _mask_secret(str(e), api_key), response=e.response
                    ) from None

    def _parse_to_rag_format(self, raw_results: list, num_results: int,
                             backend: Optional[str] = None) -> list:
        """検索結果を rag_search 互換フォーマットに変換。

        backend はフォールバック時に実際に使ったバックエンドを渡す
        （結果の項目名がバックエンドごとに異なるため）。省略時は主バックエンド。
        """
        backend = backend or self.backend
        formatted = []
        for i, item in enumerate(raw_results):
            # 検索順位ベースの正規化スコア: 1位=1.0, 最下位=0.5
            score = round(1.0 - (i / max(num_results, 1)) * 0.5, 2)

            if backend == "duckduckgo":
                entry = {
                    "score": score,
                    "payload": {
                        "question": "",
                        "answer": _unescape_json_escapes(item.get("body", "")),
                        "content": "",
                        "source": _unescape_json_escapes(item.get("href", "")),
                        "title": _unescape_json_escapes(item.get("title", "")),
                    },
                    "collection": "web_search",
                }
            else:  # serpapi / google_cse (both use title/link/snippet)
                entry = {
                    "score": score,
                    "payload": {
                        "question": "",
                        "answer": _unescape_json_escapes(item.get("snippet", "")),
                        "content": "",
                        "source": _unescape_json_escapes(item.get("link", "")),
                        "title": _unescape_json_escapes(item.get("title", "")),
                    },
                    "collection": "web_search",
                }

            formatted.append(entry)
        return self._prefer_domains(formatted)

    def _prefer_domains(self, formatted: list) -> list:
        """W-1: 優先ドメインの結果を加点して上位へ並べ替える（除外はしない）。

        検索スコープ（`VerticalProfile.collections`）が効くのは内部 RAG だけで、
        Web 検索にはドメインの概念が無い。gov プロファイルで一般の天気サイトが
        引用に載る、という取り違えが実測で確認されている。

        ただし取得側を「一致したものだけ」に絞ると、優先ドメインに情報が無い
        質問で結果が 0 件になり、情報なし回答 → ④' の誤エスカレへ連鎖する。
        そこで **順位付けだけを変える**。非一致の結果も従来どおり残るため、
        最悪でも「並び順が変わるだけ」で情報量は減らない。
        """
        domains = [d.strip().lower().lstrip(".")
                   for d in (getattr(self.config.web_search, "preferred_domains", None) or [])
                   if d and d.strip()]
        if not domains:
            return formatted

        boost = float(getattr(self.config.web_search, "preferred_domain_boost", 0.15) or 0.0)
        hits = 0
        for entry in formatted:
            host = _url_host(entry.get("payload", {}).get("source", ""))
            matched = bool(host) and any(host == d or host.endswith("." + d) for d in domains)
            entry["preferred_domain"] = matched
            if matched:
                hits += 1
                entry["score"] = round(min(1.0, entry.get("score", 0.0) + boost), 2)

        # 一致 → スコアの順で安定ソート（同条件なら元の検索順位を保つ）。
        # 加点だけで並べ替えないのは、スコアが 1.0 で頭打ちになると
        # 「1 位の非一致」と「2 位の一致」が同点になり順位が入れ替わらないため。
        formatted.sort(key=lambda e: (e.get("preferred_domain", False), e.get("score", 0.0)),
                       reverse=True)
        logger.info(f"web_search 優先ドメイン加点: {hits}/{len(formatted)} 件が一致 "
                    f"(domains={domains}, boost={boost})")
        return formatted

    def _calculate_confidence_factors(self, scores: list,
                                      backend: Optional[str] = None) -> dict:
        """検索結果の Confidence 統計情報を算出"""
        backend = backend or self.backend
        if not scores:
            return {
                "result_count": 0,
                "avg_score": 0.0,
                "max_score": 0.0,
                "min_score": 0.0,
                "score_variance": 1.0,
                "top_score": 0.0,
                "score_spread": 0.0,
                "search_engine": backend,
            }

        # ⚠️ **正準キー（max_score / score_variance）を必ず含める。**
        # Executor は search_max_score を factors["max_score"]、
        # search_score_variance を factors["score_variance"] から読む。
        # ここが top_score / score_spread だけだと**例外にならず黙って既定値へ
        # 落ちる**ため、最高スコアが平均に潰れ、ばらつきは常に最悪値（1.0）に
        # なる。RAGSearchTool は正準名を返していたので Web だけが壊れていた。
        # top_score / score_spread は既存ログとの互換のため併存させる。
        avg_score = sum(scores) / len(scores)
        variance = sum((s - avg_score) ** 2 for s in scores) / len(scores)
        return {
            "result_count": len(scores),
            "avg_score": round(avg_score, 2),
            "max_score": max(scores),
            "min_score": min(scores),
            "score_variance": variance,
            "top_score": max(scores),
            "score_spread": round(max(scores) - min(scores), 2),
            "search_engine": backend,
        }


# =============================================================================
# ツールレジストリ
# =============================================================================

class CodeExecuteTool(BaseTool):
    """サンドボックス Python 実行ツール（P2）。

    best-effort サンドボックス:
      - 別プロセスで実行（`python -I -S`: isolated mode + site 無効）
      - resource 制限（CPU 時間 / アドレス空間 / 生成ファイルサイズ）※POSIX
      - 環境変数を最小化、stdin を遮断、一時ディレクトリで実行
      - 実時間タイムアウトで強制終了
      - AST レベルで危険モジュールの import を拒否（多層防御）

    注意: これは利便性のための隔離であり、決定的な攻撃者に対する
    セキュリティ境界ではない。信頼できないコードにはコンテナ/gVisor 等の
    外部境界を併用すること。既定では `tools.enabled` に含めず opt-in。
    """

    name = "code_execute"
    description = "Python コードをサンドボックスで実行し標準出力を返す"

    def __init__(self, config: Optional[GraceConfig] = None):
        self.config = config or get_config()
        self.cfg = self.config.code_execute

    def _static_check(self, code: str) -> tuple[bool, Optional[str]]:
        """AST で構文検証＋禁止 import / 危険属性アクセスを拒否する。"""
        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            return False, f"SyntaxError: {e}"

        denied = set(self.cfg.denied_imports)
        dangerous_attrs = {"system", "popen", "exec", "execv", "execve",
                           "spawn", "spawnv", "fork", "remove", "rmdir", "unlink"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in denied:
                        return False, f"禁止された import: {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                top = (node.module or "").split(".")[0]
                if top in denied:
                    return False, f"禁止された import: from {node.module}"
            elif isinstance(node, ast.Attribute):
                # os.system / os.popen / os.exec* 等の危険呼び出しを拒否
                if node.attr in dangerous_attrs:
                    return False, f"禁止された属性アクセス: .{node.attr}"
            elif isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Name) and fn.id in {"eval", "exec", "compile", "__import__"}:
                    return False, f"禁止された関数呼び出し: {fn.id}()"
        return True, None

    @staticmethod
    def _apply_limits(cpu_seconds: int, mem_bytes: int):
        """子プロセスで resource 制限を適用する（POSIX のみ・best-effort）。

        preexec_fn 内で例外を送出するとサブプロセス生成自体が
        "Exception occurred in preexec_fn." で失敗するため、各制限は
        個別に try/except で保護する。特に macOS(Darwin) では RLIMIT_AS を
        設定すると Python 子プロセスの起動（mmap 予約）が阻害される/設定不可の
        ことがあるため適用しない（メモリ制限は best-effort で諦める）。
        """
        import resource
        import sys

        def _safe_setrlimit(res_id, soft_hard) -> None:
            try:
                resource.setrlimit(res_id, soft_hard)
            except (ValueError, OSError, AttributeError):
                pass  # 当該プラットフォームで未対応でも他の制限は適用を続ける

        # CPU 時間（秒）— 無限ループ等を確実に停止させる主要ガード
        _safe_setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
        # アドレス空間（メモリ）— Darwin では Python 起動を妨げるため除外
        if sys.platform != "darwin":
            _safe_setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
        # 生成ファイルサイズ上限（1MB）
        _safe_setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, 1024 * 1024))

    def execute(self, code: Optional[str] = None, query: Optional[str] = None,
                **kwargs) -> ToolResult:
        start = time.time()
        source = code or query
        if not source or not isinstance(source, str) or not source.strip():
            return ToolResult(success=False, output=None,
                              error="実行する Python コードが指定されていません")

        ok, reason = self._static_check(source)
        if not ok:
            logger.warning(f"CodeExecuteTool: rejected by static check: {reason}")
            return ToolResult(success=False, output=None, error=reason,
                              confidence_factors={"rejected": True})

        cpu = max(1, int(self.cfg.timeout_seconds))
        mem_bytes = max(64, int(self.cfg.max_memory_mb)) * 1024 * 1024
        env = {"PATH": "/usr/bin:/bin", "PYTHONIOENCODING": "utf-8",
               "LC_ALL": "C.UTF-8", "HOME": "/tmp"}
        preexec = None
        if os.name == "posix":
            preexec = lambda: CodeExecuteTool._apply_limits(cpu, mem_bytes)  # noqa: E731

        try:
            with tempfile.TemporaryDirectory() as td:
                script = os.path.join(td, "snippet.py")
                with open(script, "w", encoding="utf-8") as f:
                    f.write(source)
                proc = subprocess.run(
                    [sys.executable, "-I", "-S", script],
                    cwd=td,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=cpu + 1,
                    preexec_fn=preexec,
                )
            stdout = (proc.stdout or "")[: self.cfg.max_output_chars]
            stderr = (proc.stderr or "")[: self.cfg.max_output_chars]
            elapsed = int((time.time() - start) * 1000)
            success = proc.returncode == 0
            output = stdout if success else (stdout + ("\n[stderr]\n" + stderr if stderr else ""))
            return ToolResult(
                success=success,
                output=output if output else "(出力なし)",
                error=None if success else (stderr or f"exit code {proc.returncode}"),
                execution_time_ms=elapsed,
                confidence_factors={
                    "returncode": proc.returncode,
                    "stdout_len": len(stdout),
                    "timed_out": False,
                },
            )
        except subprocess.TimeoutExpired:
            return ToolResult(
                success=False, output=None,
                error=f"実行がタイムアウトしました（{cpu}s）",
                confidence_factors={"timed_out": True},
            )
        except Exception as e:
            logger.error(f"CodeExecuteTool failed: {e}")
            return ToolResult(success=False, output=None, error=str(e))


# ReAct で Claude に渡すツールの定義（`Executor.execute_react_generator`）。名前は計画のアクション名と同じ。
# `strict` により、入力は必ずこのスキーマどおりに届く。コレクションは選ばせない（社内検索は許可された
# 全コレクションを横断して検索する）。
def _search_tool_definition(name: str, description: str, query: str) -> Dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": query}},
            "required": ["query"],
            "additionalProperties": False,
        },
    }


SEARCH_TOOL_DEFINITIONS: Dict[str, Dict[str, Any]] = {
    "rag_search": _search_tool_definition(
        "rag_search",
        "社内ナレッジ（FAQ・規程・製品文書）を意味の近さで検索し、近い順に返す。"
        "質問に答えるための根拠は、まずこのツールで探す。"
        "1 回の検索で調べる事柄は 1 つにする（複数の事柄は、呼び出しを分ける）。"
        "見つからないときは、社内文書で使われそうな別の言葉に言い換えると見つかることがある。",
        "検索文。知りたい事柄を 1 文の日本語で書く。例:「返品できる期間は商品到着から何日以内ですか」",
    ),
    "web_search": _search_tool_definition(
        "web_search",
        "Web を検索する。利用者が最新の情報を求めているとき、または社内ナレッジを検索しても"
        "答えが見つからないときだけ使う。",
        "検索語。空白で区切った数語の日本語。例:「住民票 コンビニ交付 対応時間」",
    ),
}


class ToolRegistry:
    """ツールレジストリ"""

    def __init__(self, config: Optional[GraceConfig] = None):
        self.config = config or get_config()
        self._tools: Dict[str, BaseTool] = {}
        self._register_default_tools()

    def _register_default_tools(self):
        """デフォルトツールを登録"""
        enabled_tools = self.config.tools.enabled

        if "rag_search" in enabled_tools:
            self.register(RAGSearchTool(config=self.config))

        if "web_search" in enabled_tools:
            self.register(WebSearchTool(config=self.config))

        if "reasoning" in enabled_tools:
            self.register(ReasoningTool(config=self.config))

        if "ask_user" in enabled_tools:
            self.register(AskUserTool())

        # code_execute は opt-in（既定の enabled には含めない）
        if "code_execute" in enabled_tools:
            self.register(CodeExecuteTool(config=self.config))

        logger.info(f"ToolRegistry initialized with: {list(self._tools.keys())}")

    def register(self, tool: BaseTool):
        """ツールを登録"""
        self._tools[tool.name] = tool
        logger.debug(f"Tool registered: {tool.name}")

    def get(self, name: str) -> Optional[BaseTool]:
        """ツールを取得"""
        return self._tools.get(name)

    def list_tools(self) -> List[str]:
        """登録済みツール名のリスト"""
        return list(self._tools.keys())

    def execute(self, name: str, **kwargs) -> ToolResult:
        """ツールを実行"""
        tool = self.get(name)
        if tool is None:
            return ToolResult(
                success=False,
                output=None,
                error=f"Unknown tool: {name}"
            )
        return tool.execute(**kwargs)


# =============================================================================
# ファクトリ関数
# =============================================================================

def create_tool_registry(config: Optional[GraceConfig] = None) -> ToolRegistry:
    """ToolRegistryインスタンスを作成"""
    return ToolRegistry(config=config)


# =============================================================================
# エクスポート
# =============================================================================

__all__ = [
    # Data classes
    "ToolResult",

    # Base class
    "BaseTool",

    # Tools
    "RAGSearchTool",
    "WebSearchTool",
    "ReasoningTool",
    "AskUserTool",
    "CodeExecuteTool",

    # Registry
    "ToolRegistry",
    "create_tool_registry",

    # Answer check
    "find_amount_conflicts",
]