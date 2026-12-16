#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
config.py - 設定・定数の一元管理
================================
プロジェクト全体の設定と定数を一元管理

使用箇所:
- agent_rag.py (Web UI)
- make_qa.py / register_qdrant.py / make_qa_register_qdrant_old.py (CLI)
- celery_tasks.py / celery_config.py
- helper_rag.py / helper_llm.py
- qdrant_client_wrapper.py
"""
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

# ===================================================================
# ログ設定
# ===================================================================

def quiet_noisy_loggers() -> None:
    """外部ライブラリの INFO ログ（`httpx` / `httpcore`）を WARNING 以上に絞る。

    `httpx` は 1 回の HTTP リクエストごとに INFO を 1 行出す。Qdrant の検索は
    コレクション数ぶん（GET /collections/<name>・POST .../points/count …）叩くので、
    1 回の質問でコンソールが数十行の `HTTP Request: GET http://localhost:6333/...` で
    埋まり、本当に見たい GRACE 側のログ（プラン・信頼度・エラー）が流れてしまう
    （実測 2026-09-29）。エラーは WARNING 以上で残る。

    環境変数 `GRACE_HTTP_LOG_LEVEL`（例: `INFO` / `DEBUG`）で戻せる。調査で HTTP を
    追いたいときに使う。不正な値は WARNING にする。
    """
    import logging

    name = os.getenv("GRACE_HTTP_LOG_LEVEL", "WARNING").strip().upper()
    level = logging.getLevelName(name)
    if not isinstance(level, int):
        level = logging.WARNING
    for logger_name in ("httpx", "httpcore"):
        logging.getLogger(logger_name).setLevel(level)


# `config` はほぼ全モジュールが最初に import するので、Qdrant クライアントの生成
# （起動時のヘルスチェック）より前にここで効く。
quiet_noisy_loggers()


# ===================================================================
# モデル設定
# ===================================================================

class ModelConfig:
    """LLM モデル設定（本プロジェクトの既定は Anthropic Claude）"""

    # 利用可能なモデル一覧（テキスト生成）
    AVAILABLE_MODELS: List[str] = [
        "claude-sonnet-5-5",  # デフォルト（推論・生成）
        "claude-sonnet-5",  # 旧既定（Sonnet 5。後方互換。既存設定の読み込み用。UI の選択肢からは外した）
        "claude-fable-5-1",  # 最上位（難しい推論・長時間のエージェント処理）
        "claude-opus-5-5",  # 上位（下の旧上位の後継。単価も安い）
        "claude-opus-5",  # 旧上位（後方互換。heavy_model 等の既存設定用）
        "claude-haiku-5-5",  # 軽量。light_model・チャンキングの既定。UI の選択肢（2026-10-08〜）
        "claude-haiku-4-5",  # 旧軽量（Haiku 4.5・日付なしエイリアス。後方互換。UI の選択肢からは外した）
        "claude-haiku-4-5-20251001",  # 同上の日付指定（後方互換。2026-10-08 まで light_model の既定）
        "claude-sonnet-4-6",  # 旧既定（後方互換。既存設定の読み込み用）
    ]

    # UI（ヘッダーのモデルセレクタ）に出す選択肢。
    #
    # ⚠️ `AVAILABLE_MODELS` とは別物。あちらは「このコードが単価・上限を知っている
    #    モデル」の一覧で、旧既定や日付指定エイリアスも含む。ユーザーに選ばせるのは
    #    現行世代の 4 つだけにして、同じモデルが 2 行（日付あり／なし）出るのを防ぐ。
    #    並びは上位 → 軽量の順（プルダウンの表示順）。既定は DEFAULT_MODEL。
    SELECTABLE_MODELS: List[str] = [
        "claude-fable-5-1",
        "claude-opus-5-5",
        "claude-sonnet-5-5",
        "claude-haiku-5-5",
    ]

    # ⚠️ **既定モデル名の唯一の定義**（2026-10-14〜）。下の DEFAULT_MODEL / LIGHT_MODEL を
    #    grace/config.py::LLMConfig（default_factory）・verticals.INTENT_MODEL・
    #    data_jobs / schemas の Q/A 既定・llm_compat / helper_llm の既定がすべて参照する。
    #    config/grace_config.yml には書かない（yml の値はクラス既定より優先され、ここを素通りする）。
    #    1 回だけ別モデルで動かしたいときは GRACE_LLM_MODEL / GRACE_LLM_LIGHT_MODEL を使う。
    #    tests/test_default_model_single_source.py が検査する。

    # デフォルトモデル（回答生成・推論・根拠検証・Q/A 生成）
    DEFAULT_MODEL: str = "claude-sonnet-5-5"

    # 軽量モデル（判定系: 意図分類・情報なし判定・RAG 適合性・ステップの確信度評価など）。
    # grace/config.py::LLMConfig.light_model と verticals.INTENT_MODEL の既定。
    LIGHT_MODEL: str = "claude-haiku-5-5"

    # チャンキング（データ管理タブ「① チャンキング」・チャンク化 CLI）の既定モデル。
    # DEFAULT_MODEL とは**分けて**持つ。チャンク化は 1 ファイルで数百回 LLM を呼ぶ
    # 構造化出力（JSON 分割）で、軽量モデルで足りる。DEFAULT_MODEL を変えても
    # チャンキングは変わらない。参照元: backend/app/schemas.py::ChunkingRequest /
    # backend/app/core/data_jobs.py::ChunkingParams / chunking/csv_text_to_chunks_text_csv.py
    # （chunks_all_async・--model）/ chunking/async_api_client.py::AsyncAPIClient /
    # qa_qdrant/make_qa_register_qdrant.py::CHUNK_DEFAULT_MODEL
    # （tests/test_chunking_default_model.py が検査）。
    CHUNKING_MODEL: str = LIGHT_MODEL

    # -----------------------------------------------------------------
    # Embedding（検索用途のみ Gemini）— Embedding モデル名の**唯一の定義**
    # -----------------------------------------------------------------
    # LLM（上の Anthropic モデル）と同じクラスに置き、モデル名を 1 ファイルで
    # 見渡せるようにしている。Embedding のモデル名・次元・入力上限・単価は
    # **ここだけ**に書き、他のモジュールはこの値を参照する
    # （`GeminiConfig` / `QdrantConfig` / `helper/helper_embedding.py` /
    #  `grace/config.py::EmbeddingConfig` など）。
    # `tests/test_embedding_model_single_source.py` が、コード中に
    # モデル名のリテラルが増えていないことを検査する。
    #
    # ⚠️ **変更すると既存 Qdrant コレクションは使えない。** 次元が同じでも
    #    モデルが違えばベクトルの意味が合わず、検索結果が壊れる（エラーにはならない）。
    #    変更したら全コレクションを再登録すること。RAG スコアのしきい値
    #    （`grace/config.py::reasoning_min_rag_score` 等）も測り直しが必要。
    #
    # 値は 2026-09-26 に Gemini API（models.get / embedContent）で実測:
    #   gemini-embedding-001: inputTokenLimit 2048、既定出力 3072 次元
    #   gemini-embedding-2  : inputTokenLimit 8192、既定出力 3072 次元
    # 2026-09-26 に一度 gemini-embedding-2 へ変えたが、同日 001 に戻した。
    # 既存コレクション（001 で登録）と grace_v2_local（同じ Qdrant を共用・001）を
    # そのまま使い続けるため。2 へ変えるなら上の ⚠️ のとおり全件再登録が要る。
    EMBEDDING_MODEL: str = "gemini-embedding-001"
    EMBEDDING_DIMS: int = 3072
    EMBEDDING_MAX_INPUT_TOKENS: int = 2048

    # Embedding 単価（$/1K tokens）。キーはモデル名。
    # gemini-embedding-2 は $0.20 / 1M tokens（テキスト入力・2026-09 時点の公開価格）。
    # 切り替えたときにコスト集計が既定単価へ黙って落ちないよう、候補も載せておく。
    EMBEDDING_PRICING: Dict[str, float] = {
        EMBEDDING_MODEL: 0.0001,
        "gemini-embedding-2": 0.0002,
        "text-embedding-3-small": 0.00002,
        "text-embedding-3-large": 0.00013,
    }

    # temperature / top_p / top_k を受け付けないモデル（既定値以外を送ると 400）。
    # 軽量モデルと旧既定（このリストに無いもの）は受け付ける。
    NO_TEMPERATURE_MODELS: List[str] = [
        "claude-sonnet-5-5",
        "claude-sonnet-5",
        "claude-opus-5",
        "claude-opus-5-5",
        "claude-fable-5-1",
        "claude-haiku-5-5",  # temperature は 1 以外 400、top_p / top_k も不可
    ]

    # 拡張思考の指定方法が「adaptive」のモデル。
    # `{"type": "enabled", "budget_tokens": N}` を送ると 400 になるので、
    # 思考を有効にするときは `{"type": "adaptive"}` を送る。
    ADAPTIVE_THINKING_MODELS: List[str] = [
        "claude-sonnet-5-5",
        "claude-sonnet-5",
        "claude-opus-5",
        "claude-opus-5-5",
        "claude-fable-5-1",
        "claude-haiku-5-5",  # budget_tokens は 400。disabled は effort high 以下で可（ALWAYS ではない）
    ]

    # 思考を**無効化できない**モデル（`{"type": "disabled"}` を送ると 400）。
    # thinking パラメータは省略し、深さは effort（output_config）で抑える。
    # max_tokens は「思考 + 本文」の合計上限になる点に注意（grace/llm_compat.py）。
    ALWAYS_THINKING_MODELS: List[str] = [
        "claude-sonnet-5-5",  # 2026-09-29 実機で `thinking.type.disabled` が 400 と判明（Sonnet 5 とは別）
        "claude-opus-5-5",
        "claude-fable-5-1",
    ]

    # モデル料金（$/1K tokens）。Gemini エントリは後方互換のため残置。
    #
    # ⚠️ **日付サフィックスの有無で 2 行必要。** 参照は `.get(model, <既定>)` なので、
    #    表に無いモデル名を渡しても落ちず、**静かに既定値へフォールバックする**。
    #    チャンキングの既定は 2026-10-08 から `claude-haiku-5-5`（それ以前は `claude-haiku-4-5`・日付なし。
    #    `chunking/csv_text_to_chunks_text_csv.py` / `backend/app/core/data_jobs.py`）で、
    #    以前はこの行が無かったためコストと上限が既定値で計算されていた。
    #    **既定モデル名を変えるときは、この表と MODEL_LIMITS の両方に行を足すこと。**
    MODEL_PRICING: Dict[str, Dict[str, float]] = {
        "claude-sonnet-5-5": {"input": 0.002, "output": 0.010},
        "claude-sonnet-5": {"input": 0.002, "output": 0.010},
        "claude-fable-5-1": {"input": 0.010, "output": 0.050},
        "claude-opus-5-5": {"input": 0.004, "output": 0.020},
        "claude-opus-5": {"input": 0.005, "output": 0.025},
        # Haiku 5.5 はプロンプト 100K トークン以下で $0.10 / $0.50 per MTok（超えると $0.50 / $2.50）
        "claude-haiku-5-5": {"input": 0.0001, "output": 0.0005},
        "claude-haiku-4-5": {"input": 0.001, "output": 0.005},
        "claude-haiku-4-5-20251001": {"input": 0.001, "output": 0.005},
        "claude-sonnet-4-6": {"input": 0.003, "output": 0.015},

        "gemini-3-pro-preview": {"input": 0.00125, "output": 0.010},
        "gemini-2.5-flash-preview": {"input": 0.00015, "output": 0.0035},
        "gemini-2.0-flash": {"input": 0.0001, "output": 0.0004},
        "gemini-1.5-pro": {"input": 0.00125, "output": 0.005},
        "gemini-1.5-flash": {"input": 0.000075, "output": 0.0003},
    }

    # プロンプトキャッシュの料金（入力単価に対する倍率）。`grace/usage.py` の集計が使う。
    # 読み出しはモデルで違い、表に無いモデルは 0.1 倍。書き込みは TTL 5 分で 1.25 倍。
    CACHE_READ_RATES: Dict[str, float] = {
        "claude-fable-5-1": 0.025,
        "claude-opus-5-5": 0.05,
        "claude-sonnet-5-5": 0.05,
    }
    CACHE_READ_RATE_DEFAULT: float = 0.1
    CACHE_WRITE_RATE: float = 1.25

    # モデル制限
    MODEL_LIMITS: Dict[str, Dict[str, int]] = {
        # max_tokens = コンテキスト長 / max_output = 1 応答の出力上限
        "claude-sonnet-5-5": {"max_tokens": 1000000, "max_output": 128000},
        "claude-sonnet-5": {"max_tokens": 1000000, "max_output": 128000},
        "claude-fable-5-1": {"max_tokens": 1000000, "max_output": 128000},
        "claude-opus-5-5": {"max_tokens": 1000000, "max_output": 128000},
        "claude-opus-5": {"max_tokens": 1000000, "max_output": 128000},
        "claude-haiku-5-5": {"max_tokens": 1000000, "max_output": 128000},
        "claude-haiku-4-5": {"max_tokens": 200000, "max_output": 64000},
        "claude-haiku-4-5-20251001": {"max_tokens": 200000, "max_output": 64000},
        "claude-sonnet-4-6": {"max_tokens": 200000, "max_output": 8192},

        "gemini-3-pro-preview": {"max_tokens": 1000000, "max_output": 64000},
        "gemini-2.5-flash-preview": {"max_tokens": 1000000, "max_output": 64000},
        "gemini-2.0-flash": {"max_tokens": 1000000, "max_output": 8192},
        "gemini-1.5-pro": {"max_tokens": 1000000, "max_output": 8192},
        "gemini-1.5-flash": {"max_tokens": 1000000, "max_output": 8192},
    }

    @classmethod
    def supports_temperature(cls, model: str) -> bool:
        """モデルがtemperatureパラメータをサポートするかチェック"""
        return model not in cls.NO_TEMPERATURE_MODELS

    @classmethod
    def uses_adaptive_thinking(cls, model: str) -> bool:
        """思考を `{"type": "adaptive"}` で有効にするモデルか（budget_tokens は 400）"""
        return model in cls.ADAPTIVE_THINKING_MODELS

    @classmethod
    def thinking_always_on(cls, model: str) -> bool:
        """思考を無効化できないモデルか（`{"type": "disabled"}` は 400）"""
        return model in cls.ALWAYS_THINKING_MODELS

    @classmethod
    def get_model_limits(cls, model: str) -> Dict[str, int]:
        """モデルの制限を取得"""
        return cls.MODEL_LIMITS.get(model, {"max_tokens": 128000, "max_output": 4096})

    @classmethod
    def get_model_pricing(cls, model: str) -> Dict[str, float]:
        """モデルの料金を取得"""
        return cls.MODEL_PRICING.get(model, {"input": 0.00015, "output": 0.0006})

    @classmethod
    def uses_max_completion_tokens(cls, model: str) -> bool:
        """max_completion_tokensを使用するモデルかどうか"""
        # Anthropic Claude は max_tokens（出力上限）を使用するため常に False
        return False


def get_selectable_models() -> List[str]:
    """UI（ヘッダーのモデルセレクタ）に出してよいモデル一覧を返す。

    `ModelConfig.SELECTABLE_MODELS` をそのまま返す薄い関数だが、呼び出し側
    （`backend/app/schemas.py` のバリデータ / `GET /api/models` / エージェント
    コアの上書き）が**同じ 1 箇所**を見ることを保証するために置いている。

    ⚠️ Embedding はここに含めない。Embedding は Gemini（`ModelConfig.EMBEDDING_MODEL`）
    固定で、モデルを変えると既存 Qdrant コレクションが使えなくなり
    全件再登録になる（CLAUDE.md §3 プロバイダ方針）。
    """
    return list(ModelConfig.SELECTABLE_MODELS)


# ===================================================================
# データセット設定
# ===================================================================

@dataclass
class DatasetInfo:
    """データセット情報"""
    name: str
    icon: str
    description: str
    file: Optional[str] = None
    hf_dataset: Optional[str] = None
    hf_config: Optional[str] = None
    download_url: Optional[str] = None
    split: Optional[str] = "train"
    text_field: str = "text"
    title_field: Optional[str] = None
    text_column: Optional[str] = None  # Q/A生成パイプライン（make_qa.py）用
    sample_size: int = 1000
    min_text_length: int = 100
    chunk_size: int = 300
    qa_per_chunk: int = 3
    lang: str = "ja"


class DatasetConfig:
    """データセット設定"""

    # HuggingFace/ローカルデータセット設定
    DATASETS: Dict[str, DatasetInfo] = {
        "wikipedia_ja": DatasetInfo(
            name="Wikipedia日本語版",
            icon="📚",
            description="Wikipedia日本語版の記事データ（百科事典的知識）",
            hf_dataset="wikimedia/wikipedia",
            hf_config="20231101.ja",
            text_field="text",
            title_field="title",
            text_column="Combined_Text",
            file="OUTPUT/preprocessed_wikipedia_ja.csv",
            sample_size=1000,
            min_text_length=200,
            chunk_size=250,
            qa_per_chunk=3,
            lang="ja",
        ),
        "wikipedia_ja_5per": DatasetInfo(
            name="Wikipedia日本語版（5%サンプル）",
            icon="📚",
            description="Wikipedia日本語版の5%サンプルデータ（前処理済み）",
            file="OUTPUT/wikipedia_ja_5per_chunks_cleaned.csv",
            text_field="text",
            text_column="text",
            sample_size=999999,  # 実質的にファイル全体を使用
            min_text_length=100,
            chunk_size=250,
            qa_per_chunk=3,
            lang="ja",
        ),
        "japanese_text": DatasetInfo(
            name="日本語Webテキスト（CC100）",
            icon="📰",
            description="日本語Webテキストコーパス",
            hf_dataset="range3/cc100-ja",
            text_field="text",
            text_column="Combined_Text",
            file="OUTPUT/preprocessed_japanese_text.csv",
            sample_size=1000,
            min_text_length=10,
            chunk_size=200,
            qa_per_chunk=2,
            lang="ja",
        ),
        "fineweb_edu_ja": DatasetInfo(
            name="FineWeb-Edu日本語版",
            icon="🎓",
            description="教育的価値の高い高品質な日本語Webテキスト",
            hf_dataset="hotchpotch/fineweb-2-edu-japanese",
            text_field="text",
            text_column="Combined_Text",
            file="OUTPUT/preprocessed_fineweb_edu_ja.csv",
            sample_size=1000,
            min_text_length=150,
            chunk_size=300,
            qa_per_chunk=3,
            lang="ja",
        ),
        "cc_news": DatasetInfo(
            name="CC-News（英語ニュース）",
            icon="🌐",
            description="Common Crawl英語ニュース記事",
            hf_dataset="cc_news",
            text_field="text",
            title_field="title",
            text_column="Combined_Text",
            file="OUTPUT/preprocessed_cc_news.csv",
            sample_size=500,
            min_text_length=100,
            chunk_size=300,
            qa_per_chunk=5,
            lang="en",
        ),
        "livedoor": DatasetInfo(
            name="Livedoorニュースコーパス",
            icon="📰",
            description="Livedoorニュース日本語記事（9カテゴリ、全7,376件）",
            download_url="https://www.rondhuit.com/download/ldcc-20140209.tar.gz",
            text_field="content",
            title_field="title",
            text_column="Combined_Text",
            file="OUTPUT/preprocessed_livedoor.csv",
            split=None,
            sample_size=7376,
            min_text_length=100,
            chunk_size=200,
            qa_per_chunk=4,
            lang="ja",
        ),
    }

    # RAG用データセット設定 (helper_rag.py互換)
    RAG_DATASETS: Dict[str, Dict[str, Any]] = {
        "customer_support_faq": {
            "name": "カスタマーサポート・FAQ",
            "icon": "💬",
            "required_columns": ["question", "answer"],
            "description": "カスタマーサポートFAQデータセット",
            "combine_template": "{question} {answer}",
            "port": 8501
        },
        "medical_qa": {
            "name": "医療QAデータ",
            "icon": "🏥",
            "required_columns": ["Question", "Complex_CoT", "Response"],
            "description": "医療質問回答データセット",
            "combine_template": "{question} {complex_cot} {response}",
            "port": 8503
        },
        "sciq_qa": {
            "name": "科学・技術QA（SciQ）",
            "icon": "🔬",
            "required_columns": ["question", "correct_answer"],
            "description": "科学・技術質問回答データセット",
            "combine_template": "{question} {correct_answer}",
            "port": 8504
        },
        "legal_qa": {
            "name": "法律・判例QA",
            "icon": "⚖️",
            "required_columns": ["question", "answer"],
            "description": "法律・判例質問回答データセット",
            "combine_template": "{question} {answer}",
            "port": 8505
        },
        "trivia_qa": {
            "name": "雑学QA（TriviaQA）",
            "icon": "🎯",
            "required_columns": ["question", "answer"],
            "description": "雑学質問回答データセット",
            "combine_template": "{question} {answer} {entity_pages} {search_results}",
            "port": 8506
        }
    }

    @classmethod
    def get_dataset(cls, dataset_type: str) -> Optional[DatasetInfo]:
        """データセット情報を取得"""
        return cls.DATASETS.get(dataset_type)

    @classmethod
    def get_dataset_dict(cls, dataset_type: str) -> Dict[str, Any]:
        """データセット情報を辞書形式で取得（後方互換性用）"""
        info = cls.DATASETS.get(dataset_type)
        if info is None:
            return {}

        return {
            "name": info.name,
            "icon": info.icon,
            "description": info.description,
            "file": info.file,
            "hf_dataset": info.hf_dataset,
            "hf_config": info.hf_config,
            "download_url": info.download_url,
            "split": info.split,
            "text_field": info.text_field,
            "title_field": info.title_field,
            "text_column": info.text_column,
            "sample_size": info.sample_size,
            "min_text_length": info.min_text_length,
            "chunk_size": info.chunk_size,
            "qa_per_chunk": info.qa_per_chunk,
            "lang": info.lang,
        }

    @classmethod
    def get_all_dataset_names(cls) -> List[str]:
        """全データセット名のリストを取得"""
        return list(cls.DATASETS.keys())

    @classmethod
    def get_rag_config(cls, dataset_type: str) -> Dict[str, Any]:
        """RAGデータセット設定を取得"""
        return cls.RAG_DATASETS.get(dataset_type, {
            "name": "未知のデータセット",
            "icon": "❓",
            "required_columns": [],
            "description": "未知のデータセット",
            "combine_template": "{}",
            "port": 8500
        })


# ===================================================================
# Q/A生成設定
# ===================================================================

class QAGenerationConfig:
    """Q/A生成設定"""

    # 質問タイプ階層構造
    QUESTION_TYPES_HIERARCHY: Dict[str, Dict[str, str]] = {
        "basic": {
            "definition": "定義型（〜とは何ですか？）",
            "identification": "識別型（〜の例を挙げてください）",
            "enumeration": "列挙型（〜の種類/要素は？）"
        },
        "understanding": {
            "cause_effect": "因果関係型（〜の結果/影響は？）",
            "process": "プロセス型（〜はどのように行われますか？）",
            "mechanism": "メカニズム型（〜の仕組みは？）",
            "comparison": "比較型（〜と〜の違いは？）"
        },
        "application": {
            "synthesis": "統合型（〜を組み合わせるとどうなりますか？）",
            "evaluation": "評価型（〜の長所と短所は？）",
            "prediction": "予測型（〜の場合どうなりますか？）",
            "practical": "実践型（〜はどのように活用されますか？）"
        }
    }

    # デフォルトのカバレージ閾値
    DEFAULT_COVERAGE_THRESHOLD: float = 0.58

    # デフォルトのバッチサイズ
    DEFAULT_BATCH_CHUNKS: int = 3

    # デフォルトのトークン制限
    DEFAULT_MIN_TOKENS: int = 150
    DEFAULT_MAX_TOKENS: int = 400


# ===================================================================
# Qdrant設定
# ===================================================================

class QdrantConfig:
    """Qdrant設定"""

    HOST: str = "localhost"
    PORT: int = 6333
    URL: str = f"http://{HOST}:{PORT}"
    DOCKER_IMAGE: str = "qdrant/qdrant"
    HEALTH_CHECK_ENDPOINT: str = "/collections"
    DEFAULT_TIMEOUT: int = 30
    DEFAULT_VECTOR_SIZE: int = ModelConfig.EMBEDDING_DIMS
    DEFAULT_EMBEDDING_MODEL: str = ModelConfig.EMBEDDING_MODEL


# ===================================================================
# パス設定
# ===================================================================

class PathConfig:
    """パス設定"""

    BASE_DIR: Path = Path(__file__).parent
    OUTPUT_DIR: Path = BASE_DIR / "OUTPUT"
    QA_OUTPUT_DIR: Path = BASE_DIR / "qa_output"
    DATASETS_DIR: Path = BASE_DIR / "datasets"
    TEMP_DIR: Path = BASE_DIR / "temp_uploads"
    LOG_DIR: Path = BASE_DIR / "logs"

    @classmethod
    def ensure_dirs(cls) -> None:
        """必要なディレクトリを作成"""
        cls.OUTPUT_DIR.mkdir(exist_ok=True)
        cls.QA_OUTPUT_DIR.mkdir(exist_ok=True)
        cls.DATASETS_DIR.mkdir(exist_ok=True)
        cls.TEMP_DIR.mkdir(exist_ok=True)
        cls.LOG_DIR.mkdir(exist_ok=True)


# ===================================================================
# Celery設定
# ===================================================================

class CeleryConfig:
    """Celery設定"""

    BROKER_URL: str = "redis://localhost:6379/0"
    RESULT_BACKEND: str = "redis://localhost:6379/0"
    TASK_SERIALIZER: str = "json"
    ACCEPT_CONTENT: List[str] = ["json"]
    RESULT_SERIALIZER: str = "json"
    TIMEZONE: str = "Asia/Tokyo"
    ENABLE_UTC: bool = True
    TASK_TIME_LIMIT: int = 300  # 5分
    TASK_SOFT_TIME_LIMIT: int = 240  # 4分
    WORKER_CONCURRENCY: int = 8  # LLM/Embedding APIレート制限対策のためデフォルトを8に設定
    WORKER_PREFETCH_MULTIPLIER: int = 1


# ===================================================================
# Cohere API設定
# ===================================================================

class CohereConfig:
    """Cohere API設定"""
    API_KEY: Optional[str] = os.getenv("COHERE_API_KEY")
    RERANK_MODEL: str = "rerank-multilingual-v3.0"


# ===================================================================
# Gemini API設定
# ===================================================================

class GeminiConfig:
    """Gemini API設定（Embedding 用。モデル名の定義は ModelConfig.EMBEDDING_MODEL。LLM の既定は Anthropic Claude=ModelConfig。下記 LLM モデルは後方互換）"""

    # 利用可能なモデル一覧
    AVAILABLE_MODELS: List[str] = [
        "gemini-2.5-flash",  # デフォルト
        "gemini-2.5-pro-preview",
        "gemini-2.5-flash-preview",
        "gemini-2.0-flash",
    ]

    # デフォルトモデル
    DEFAULT_MODEL: str = "gemini-2.5-flash"

    # Embedding モデル・次元数（定義は ModelConfig。ここは参照のみ）
    EMBEDDING_MODEL: str = ModelConfig.EMBEDDING_MODEL
    EMBEDDING_DIMS: int = ModelConfig.EMBEDDING_DIMS

    # 思考レベル
    DEFAULT_THINKING_LEVEL: str = "low"  # "low" or "high"

    # 温度設定（Gemini 3推奨: 1.0）
    DEFAULT_TEMPERATURE: float = 1.0

    # モデル料金（1000トークンあたりのドル）
    MODEL_PRICING: Dict[str, Dict[str, float]] = {
        "gemini-2.5-flash": {"input": 0.00015, "output": 0.0006},
        "gemini-2.5-flash-preview": {"input": 0.00015, "output": 0.0006},
        "gemini-2.5-pro-preview": {"input": 0.00125, "output": 0.005},
        "gemini-2.0-flash": {"input": 0.0001, "output": 0.0004},
    }

    # モデル制限
    MODEL_LIMITS: Dict[str, Dict[str, int]] = {
        "gemini-2.5-flash": {"max_input_tokens": 1000000, "max_output_tokens": 64000},
        "gemini-2.5-flash-preview": {"max_input_tokens": 1000000, "max_output_tokens": 64000},
        "gemini-2.5-pro-preview": {"max_input_tokens": 1000000, "max_output_tokens": 64000},
        "gemini-2.0-flash": {"max_input_tokens": 1000000, "max_output_tokens": 8192},
    }

    @classmethod
    def get_model_limits(cls, model: str) -> Dict[str, int]:
        """モデルの制限を取得"""
        return cls.MODEL_LIMITS.get(
            model,
            {"max_input_tokens": 128000, "max_output_tokens": 8192}
        )

    @classmethod
    def get_model_pricing(cls, model: str) -> Dict[str, float]:
        """モデルの料金を取得"""
        return cls.MODEL_PRICING.get(model, {"input": 0.001, "output": 0.004})

    @classmethod
    def supports_thinking_level(cls, model: str) -> bool:
        """モデルがthinking_levelをサポートするかチェック"""
        return model.startswith("gemini-3")


# ===================================================================
# RAG Agent設定
# ===================================================================

class AgentConfig:
    """エージェント設定"""

    # RAG検索設定
    RAG_DEFAULT_COLLECTION: str = "wikipedia_ja_5per"  # Default collection to search
    RAG_AVAILABLE_COLLECTIONS: List[str] = [  # List of available collections
        "wikipedia_ja_5per",
        "cc_news_5per",
        "fineweb_edu_ja_5per",
    ]
    # P-06: 3 → 5。候補は常に 20 件取得済み（agent_tools.search_collection の limit=20）で、
    # ここは「閾値を通過した候補から何件を出典として残すか」の絞り込みにすぎない。
    # したがって引き上げても Qdrant アクセスも埋め込み生成も増えず、増えるのは
    # reasoning / groundedness プロンプトへ載る本文だけ。実測で groundedness の
    # 判定可能 claim が 11 件中 7 件に留まっており（neutral = 根拠が見つからない）、
    # 出典を増やすのが最も素直な対処。
    RAG_SEARCH_LIMIT: int = 5
    RAG_SCORE_THRESHOLD: float = 0.50  # 検索結果として採用する最小スコア (0.7 -> 0.5に緩和)

    # エージェントモデル設定
    # [MIGRATION gemini→anthropic] 既定 LLM を Anthropic Claude に統一
    MODEL_NAME: str = ModelConfig.DEFAULT_MODEL

    # ロギング設定
    CHAT_LOG_FILE_NAME: str = "agent_chat.log"
    CHAT_LOG_LEVEL: str = "INFO"


# ===================================================================
# LLMプロバイダー設定
# ===================================================================

class LLMProviderConfig:
    """LLMプロバイダー設定"""

    # デフォルトプロバイダー
    # [MIGRATION gemini→anthropic] LLM は Anthropic、Embedding は Gemini 維持
    DEFAULT_LLM_PROVIDER: str = "anthropic"  # "anthropic" / "openai" / "gemini"
    DEFAULT_EMBEDDING_PROVIDER: str = "gemini"  # Embedding は Gemini（ModelConfig.EMBEDDING_MODEL）

    @classmethod
    def get_embedding_dims(cls, provider: Optional[str] = None) -> int:
        """プロバイダーに応じたEmbedding次元数を取得"""
        provider = provider or cls.DEFAULT_EMBEDDING_PROVIDER
        if provider.lower() == "gemini":
            return GeminiConfig.EMBEDDING_DIMS
        else:
            return QdrantConfig.DEFAULT_VECTOR_SIZE


# ===================================================================
# 後方互換性のためのエイリアス
# ===================================================================

# helper_rag.py の AppConfig 互換
class AppConfig(ModelConfig):
    """AppConfig互換クラス (後方互換性用)"""
    pass


# DATASET_CONFIGS 辞書形式（後方互換性用）
def get_dataset_configs() -> Dict[str, Dict[str, Any]]:
    """DATASET_CONFIGS辞書を取得（後方互換性用）"""
    return {
        name: DatasetConfig.get_dataset_dict(name)
        for name in DatasetConfig.get_all_dataset_names()
    }


# グローバル変数として公開（後方互換性用）
DATASET_CONFIGS = get_dataset_configs()
NO_TEMPERATURE_MODELS = ModelConfig.NO_TEMPERATURE_MODELS


def supports_temperature(model: str) -> bool:
    """temperatureサポートチェック（後方互換性用）"""
    return ModelConfig.supports_temperature(model)
