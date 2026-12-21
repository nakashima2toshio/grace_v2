# backend/app/core/support_agent.py
"""GRACE-Support コアサービス（UI 非依存・イベント発行型）。

かつての CLI（`agent_support_example.py::run_support_agent()`）から、標準出力
（print/_banner）への密結合を分離した版。処理パイプライン（①〜⑥、④'・④救済・
二段判定）は当時と同一で、変えたのは「入出力の経路」だけ:

- 途中経過は `emit(SupportEvent)` コールバックで通知する
  （Web は SSE ストリームへ配線する）
- ⑥ の HITL CONFIRM は `confirm` コールバックで解決する
  （Web は `InterventionBridge` の承認待ち。`AUTO_PROCEED`（無条件承認）は
  テスト用であり、Web 側へ持ち込まないこと＝受け入れ条件 §5-2）

> CLI 本体は 2026-09-19 に削除した（機能確認用の薄いラッパだったため）。
> 現在の入口は FastAPI（`backend/app/main.py`）＋ React（`frontend/`）のみ。

設計: backend/app/core/docs/core_process_flow.md §1 ／ 業界特化: backend/app/core/docs/verticals.md
"""
from __future__ import annotations

import copy
import os
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.app.core.gates import (
    _answer_gate,
    _citation_text,
    _collect_citations,
    _collect_source_texts,
    _contradicted_claims,
    _decide_action,
    _detect_no_info_answer,
    _merge_citations,
    _pick_groundedness,
    _should_force_escalate,
    _should_rescue_unaffirmed,
    _web_citations,
    _web_source_texts,
    answer_cites_sources,
    create_intent_classifier,
    create_no_info_judge,
    deferred_main_questions,
    drop_uncited_web_citations,
    ensure_out_of_scope_notice,
    judge_model,
    split_by_scope,
)
from backend.app.core.question_refiner import original_as_topic, refine_question
from backend.app.core.verticals import (
    DEFAULT_QUERY,
    PROFILES,
    ActionRequest,
    Decision,
    Intent,
)
from config import get_selectable_models
from grace import (
    ActionDecision,
    InterventionAction,
    InterventionLevel,
    InterventionRequest,
    InterventionResponse,
    create_executor,
    create_intervention_handler,
    create_planner,
    create_source_agreement_calculator,
    create_tool_registry,
    get_config,
)
from grace.confidence import create_groundedness_verifier
from grace.usage import UsageTracker, attach_usage_tracker, cost_limit, format_usage
from support_actions import create_action_backend, create_identity_verifier

# 非対話 CLI 用: CONFIRM/ESCALATE を自動承認するレスポンス（実行はドライランで安全）。
# Web（backend.app.api）では使用禁止 — 承認は必ず InterventionBridge を経由する。
AUTO_PROCEED = InterventionResponse(action=InterventionAction.PROCEED)


# =============================================================================
# イベントモデル
# =============================================================================

# パイプラインのステップ ID（UI のタイムライン表示と対応）
STEP_IDS = (
    "analyze",     # 0-(A) 質問の整理（LLM）→ 話題が複数なら選択
    "profile",     # 0-(B) 業界プロファイル適用（--vertical 指定時のみ）
    "plan",        # ① Plan
    "execute",     # ② Execute（内部RAG → reasoning）
    "confidence",  # ③ Groundedness
    "gate",        # ④ 回答ゲート＋強制エスカレ＋④-救済
    "web",         # ⑤ Web フォールバック
    "no_info",     # ④' 情報なし回答検知
    "action",      # ⑥ Action（本人確認 → HITL CONFIRM → 実行）
)


@dataclass
class SupportEvent:
    """パイプラインの進捗イベント。

    type:
      - "step"         : ステップの開始/終了/スキップ（status = started/finished/skipped）
      - "log"          : 途中経過メッセージ（CLI の print に相当）
      - "intervention" : HITL 承認待ち（フロントは CONFIRM モーダルを表示）
      - "result"       : 最終結果（data に SupportResult の dict）
      - "error"        : 実行エラー
    """

    type: str
    step: Optional[str] = None
    status: Optional[str] = None
    title: str = ""
    message: str = ""
    data: Dict[str, Any] = field(default_factory=dict)


EmitFn = Callable[[SupportEvent], None]
ConfirmFn = Callable[[InterventionRequest], InterventionResponse]


@dataclass
class QuestionCluster:
    """1 つの主質問と、それに従属する関連質問のまとまり。

    複数質問クエリの採用単位。**主質問だけを採用単位にしてはいけない。**
    関連質問は主質問に従属しており（例:「住民票の取り方は？ **その手数料は？**」の
    「その手数料」）、切り離すと主質問の回答自体が不完全になる。
    設計: `backend/app/core/docs/core_process_flow.md` §1.6
    """

    main: str                                        # 主質問（独立したトピック）
    related: List[str] = field(default_factory=list)  # 主質問に従属する関連質問


@dataclass
class SupportResult:
    """サポート回答の結果。"""

    answer: Optional[str]
    citations: List[str] = field(default_factory=list)
    groundedness: float = 0.0
    groundedness_decided: int = 0      # 判定できた主張数（supported+contradicted）。0=判定不能（中立）
    decision: Decision = "escalate"
    warning: bool = False              # 中信頼（未確認）の注意書きを付けるか
    used_web: bool = False             # Web を使ったか（executor の Web 検索 or ⑤ フォールバック）
    source_agreement: Optional[float] = None  # 内部×Web の意味的一致度（相互検証）
    contradiction: bool = False        # 矛盾の可能性
    action: Optional[ActionRequest] = None    # 実施（予定）のアクション
    action_result: Optional[str] = None       # アクションの結果メッセージ
    vertical: Optional[str] = None            # 適用した業界プロファイル
    overall_confidence: float = 0.0
    intent: Optional[Intent] = None           # 意図分類の結果（二段判定が走った場合）
    forced_escalate: bool = False             # エスカレ語による強制エスカレか（KPI 計測用）
    identity_checked: bool = False            # 本人確認ステップが起動したか（KPI 計測用）
    no_info_detected: bool = False            # 「情報なし回答」検知で escalate に倒したか
    web_reused: bool = False                  # ⑤ で executor の Web 結果を再利用したか（重複推論の省略）

    # --- 複数質問クエリ（`backend/app/core/docs/core_process_flow.md` §1.6）---------------
    # ⚠️ すべて optional。単一質問では既定値のままで、旧フロント・既存 API
    #    クライアントの挙動は変わらない。
    is_multi_question: bool = False                   # 複数質問と判定されたか
    question_clusters: List[QuestionCluster] = field(default_factory=list)
    adopted_cluster_index: Optional[int] = None       # 採用したクラスタの位置
    # 再構成後の質問文。**原文とは別に保持する。**
    # 再構成は LLM が行うため誤りうる。利用者が「何を質問として解釈されたか」を
    # 検証できるよう、UI へ出す前提で原文を潰さずに持つ（§5.4）。
    reconstructed_query: Optional[str] = None
    # 🔴 採用しなかった主質問。**必ず返すこと。**
    #    これを返さないと「片方が無言で落ち、しかも support_rate が高いため
    #    高信頼として提示される」という最も危険な事故（§概要）と区別がつかない。
    deferred_questions: List[str] = field(default_factory=list)
    # 担当範囲外と判定した主質問と、それに添える窓口案内。
    # ⚠️ `deferred_questions` と混ぜない。保留は「範囲内だが今回は答えていない」、
    #    こちらは「範囲外なので答えない」で、利用者に伝えるべきことが違う。
    out_of_scope_questions: List[str] = field(default_factory=list)
    out_of_scope_guidance: str = ""

    # 業界のナレッジが Qdrant に無いときの警告（P-09。`_scope_warning`）
    scope_warning: str = ""

    # 外部の文章に、AI への命令のような文が見つかったときの警告（`grace/untrusted.py`）
    security_notes: List[str] = field(default_factory=list)
    injection_detected: bool = False          # 登録した文書で見つけて、有人へ回したか

    # LLM の呼び出し回数・トークン・コスト（`grace/usage.py::UsageTracker.summary()`）
    usage: Optional[Dict[str, Any]] = None


def result_to_dict(result: SupportResult) -> Dict[str, Any]:
    """SupportResult を JSON 化可能な dict にする（API レスポンス・result イベント用）。"""
    return asdict(result)


# =============================================================================
# ⑥ の承認待ちの保存と再開（段階 B・設計: `backend/app/core/docs/job_store.md` §4.5）
# =============================================================================

# 承認待ちのあいだの action_result（保存した結果に入る。再開すると実際の結果で上書きする）
PENDING_ACTION_MESSAGE = "承認待ちです（'{action_type}'）"

# 再開のときの結果の文（`_perform_action` の文と同じにする。画面・評価が同じ文を前提にしている）
_REJECTED_MESSAGE = "アクション '{action_type}' はキャンセルされました"
_TIMEOUT_MESSAGE = ("承認待ちがタイムアウトしたため '{action_type}' は実行せず、"
                    "有人対応へエスカレーションします")
_TIMEOUT_EVENT_MESSAGE = "承認待ちがタイムアウトしました → 安全側（実行せず有人対応へ）"


@dataclass
class DeferredAction:
    """⑥ の承認を待たずに、保存して終わるときの runner の戻り値。

    `jobs.JobManager` が受け取り、`payload` を保存して `intervention`（waiting）を出し、
    ジョブを `running` のまま残す（ワーカースレッドは終わる）。承認・拒否・期限切れのときに
    `resume_support_action(payload, ...)` で ⑥ だけを閉じる。

    `payload` の中身（JSON にできる値だけ）:
        - `action`: `ActionRequest` の dict（`action_type` / `args` / `requires_confirmation`）
        - `dry_run`: 実行先を作り直すときの値（`create_action_backend(dry_run=...)`）
        - `backend` / `identity_checked`: ⑥ の step イベントに載せる値
        - `intervention`: 承認ダイアログに出す値（`message` / `level` / `reason` / `options` /
          `confidence_score` / `timeout_seconds`）
        - `result`: ⑥ 以外を終えた `SupportResult` の dict（`action_result` は承認待ちの文）
    """

    payload: Dict[str, Any]


def resume_support_action(
    payload: Dict[str, Any],
    decision: str,
    emit: Optional[EmitFn] = None,
    intervention_id: str = "",
) -> Dict[str, Any]:
    """保存した ⑥ の承認待ちを閉じる（AI は呼ばない）。

    Args:
        payload: `DeferredAction.payload`
        decision: `"approve"`（実行する）/ `"reject"`（実行しない）/ `"timeout"`（期限切れ・実行しない）
        emit: 進捗イベントの出し先
        intervention_id: 承認 ID（イベントに載せる）

    Returns:
        `SupportResult` の dict（`action_result` を実際の結果で書き換えたもの）。
        `result` イベントも出す。

    ⚠️ 実行するのは `decision == "approve"` のときだけ。呼び出し側（`jobs.py`）は、
    保存から承認待ちを**取り出せたとき 1 回だけ**呼ぶ（2 回目の承認では呼ばない）。
    """
    _emit: EmitFn = emit or (lambda _e: None)
    action = ActionRequest(**payload["action"])
    if decision == "approve":
        _emit(SupportEvent(
            type="intervention", step="action", status="resolved",
            data={"intervention_id": intervention_id,
                  "action": InterventionAction.PROCEED.value},
        ))
        backend = create_action_backend(dry_run=bool(payload.get("dry_run", True)))
        message = backend.execute(action.action_type, action.args).message
    elif decision == "reject":
        _emit(SupportEvent(
            type="intervention", step="action", status="resolved",
            data={"intervention_id": intervention_id,
                  "action": InterventionAction.CANCEL.value},
        ))
        message = _REJECTED_MESSAGE.format(action_type=action.action_type)
    elif decision == "timeout":
        _emit(SupportEvent(
            type="intervention", step="action", status="timeout",
            message=_TIMEOUT_EVENT_MESSAGE,
            data={"intervention_id": intervention_id},
        ))
        message = _TIMEOUT_MESSAGE.format(action_type=action.action_type)
    else:
        raise ValueError(f"decision は approve / reject / timeout のどれか: {decision!r}")

    _emit(SupportEvent(type="log", step="action", message=f"  [action] {message}", data={}))
    _emit(SupportEvent(
        type="step", step="action", status="finished",
        data={
            "action_type": action.action_type,
            "backend": payload.get("backend"),
            "dry_run": payload.get("dry_run"),
            "identity_checked": payload.get("identity_checked", False),
            "result_message": message,
        },
    ))
    result = dict(payload["result"])
    result["action_result"] = message
    _emit(SupportEvent(type="result", data=result))
    return result


# =============================================================================
# アクション実行（本人確認 → HITL CONFIRM → バックエンド）
# =============================================================================

def _perform_action(
    action: ActionRequest,
    handler,
    backend,
    identity_verifier=None,
    identity: Optional[Dict[str, str]] = None,
    emit_log: Optional[Callable[[str], None]] = None,
    defer: Optional[Callable[[ActionDecision], str]] = None,
) -> str:
    """本人確認 → HITL（CONFIRM 承認）→ バックエンド実行 の順でアクションを行う。

    - 本人確認（identity_verifier 指定時）: 提示された識別子を照合し、未確認なら
      アクションを実行せず有人対応へ引き継ぐ（安全側）
    - CONFIRM: 副作用のある操作（requires_confirmation=True。create_ticket /
      send_reply 等）は必ず intervention の承認を経由する。承認待ちがタイムアウト
      した場合（timeout_reached）は実行せず有人対応へエスカレーションする
      （安全側＝escalate に倒す）。escalate_to_human は引き継ぎそのもの
      （requires_confirmation=False）なので承認を経由せず直接実行する。
      ⚠️ **バックエンドが副作用を持たないとき（dry-run）は承認を求めない。**
      承認は「取り消せない操作の前に人を挟む」ための仕組みなので、起票も送信も
      しない実行では目的を果たさない。それでも求めると、押されないまま
      `intervention.default_timeout` ぶん待って有人対応へ倒れる
      （grace_v2_local で実測 2026-09-03: 所要 8 分 22 秒のうち 5 分がこの空転）。
      判定は `ActionBackend.has_side_effects`（既定 True＝安全側）で行う。
    - 実行: backend（dry-run / webhook / pseudo）に委譲（support_actions.py）
    - `defer` を渡すと、承認が要るときに**待たずに** `defer(decision)` を呼び、その戻り値
      （承認待ちの文）を返す。実行もしない。承認待ちの保存と再開は呼び出し側が行う
      （段階 B。`backend/app/core/docs/job_store.md` §4.5）。本人確認はその前に済ませる。
    """
    log = emit_log or print
    if identity_verifier is not None:
        result = identity_verifier.verify(identity)
        status = "確認済み" if result.verified else "未確認"
        log(f"   [action] 本人確認（{result.method}）: {status} — {result.detail}")
        if not result.verified:
            return (f"本人確認が完了しないため '{action.action_type}' は実行せず、"
                    "有人対応へ引き継ぎます")

    # intervention.py: 副作用のあるアクションのみ、実行前に人間の承認（CONFIRM）を求める。
    # escalate_to_human 等の承認不要アクションは待たせず直接実行する（引き継ぎの取りこぼし防止）。
    # dry-run（副作用なし）では承認を省く。既定 True なので、属性を持たない
    # バックエンドや新規バックエンドは従来どおり承認を経由する。
    needs_confirmation = action.requires_confirmation and getattr(
        backend, "has_side_effects", True
    )
    if action.requires_confirmation and not needs_confirmation:
        log(f"   [action] 副作用なし（{backend.name}）のため承認を省略します")
    if needs_confirmation:
        decision = ActionDecision(
            level=InterventionLevel.CONFIRM,
            confidence_score=0.5,
            reason=f"アクション実行前の確認: {action.action_type}",
        )
        if defer is not None:
            return defer(decision)
        response = handler.handle(decision)
        if not response.should_continue:
            if response.timeout_reached:
                return (f"承認待ちがタイムアウトしたため '{action.action_type}' は実行せず、"
                        "有人対応へエスカレーションします")
            return f"アクション '{action.action_type}' はキャンセルされました"

    outcome = backend.execute(action.action_type, action.args)
    return outcome.message


# =============================================================================
# 業界のナレッジが無いときの警告（P-09）
# =============================================================================

def _scope_warning(tool_registry, profile) -> str:
    """業界のコレクションが Qdrant に 1 つも無ければ、利用者へ知らせる文を返す。無ければ空。

    検索ツールは、業界のコレクションが無いと業界の外を探さない（`RAGSearchTool._apply_allowed_collections`）。
    社内ナレッジが 0 件のまま Web 検索や有人へ進むので、なぜ社内の答えが出ないのかを先に知らせる。
    Qdrant につながらないとき（`search_candidates` が None）は、別の失敗なのでここでは知らせない。
    """
    if profile is None or not profile.collections:
        return ""
    rag = tool_registry.get("rag_search") if hasattr(tool_registry, "get") else None
    if rag is None or not hasattr(rag, "search_candidates"):
        return ""
    try:
        found = rag.search_candidates(None, list(profile.collections))
    except Exception:  # noqa: BLE001 - 確かめられなければ知らせない（検索側が改めて失敗する）
        return ""
    if found is None or found:
        return ""
    return (
        f"業界「{profile.name}」のナレッジ（{'・'.join(profile.collections)}）が Qdrant にありません。"
        "社内ナレッジを使わずに答えています。"
    )


# =============================================================================
# 怪しい文（プロンプトインジェクション）の警告
# =============================================================================

def _injection_notes(tool_registry, step_results) -> Tuple[List[str], List[str]]:
    """(Web の結果を除いた知らせ, 登録した文書に見つかった知らせ)。無ければどちらも空。"""
    web_tool = tool_registry.get("web_search") if hasattr(tool_registry, "get") else None
    urls = list(dict.fromkeys(h.where for h in getattr(web_tool, "injection_hits", None) or []))
    web = [f"怪しい指示が書かれた Web の結果を {len(urls)} 件除きました（{'・'.join(urls)}）"] if urls else []
    found = dict.fromkeys(
        note for sr in step_results or [] for note in getattr(sr, "injection_notes", None) or []
    )
    internal = [f"登録された文書に、AI への指示のような文があります（{note}）" for note in found]
    return web, internal


# =============================================================================
# コアパイプライン（イベント発行型）
# =============================================================================

def run_support_agent_core(
    query: str = DEFAULT_QUERY,
    verbose: bool = False,
    use_web: bool = True,
    do_action: bool = True,
    dry_run: bool = True,
    vertical: Optional[str] = None,
    model: Optional[str] = None,
    identity: Optional[Dict[str, str]] = None,
    emit: Optional[EmitFn] = None,
    confirm: Optional[ConfirmFn] = None,
    defer_action: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Optional[SupportResult]:
    """GRACE-Support パイプラインを実行する（CLI 版 `run_support_agent` と同等）。

    Args:
        model: 使用する LLM。None（既定）なら config/grace_config.yml の
            llm.model のまま。指定する場合は `config.get_selectable_models()`
            に含まれる値のみ許可する。判定系が使う light_model は上書きしない。
        emit: 進捗イベントのコールバック（None なら通知なし）
        confirm: HITL CONFIRM/ESCALATE の解決コールバック。
            None の場合は自動承認（CLI 互換。既定ドライランのため安全）。
            Web からは必ず InterventionBridge.resolver を渡すこと。
        defer_action: ⑥ の承認待ちを保存して終わるときの受け取り先（段階 B）。
            渡すと、⑥ で承認が要るときに待たずに残りの組み立てを終え、最後に
            `result` イベントを出す代わりに `defer_action(payload)` を呼ぶ
            （`payload` は `DeferredAction.payload` の形）。⑥ の step の finished も出さない
            （どちらも `resume_support_action()` が出す）。None（既定）なら今どおり待つ。
            渡すのはジョブの runner（`jobs._support_runner`）だけ。
    """
    _emit: EmitFn = emit or (lambda _e: None)
    usage = UsageTracker()   # このリクエストの LLM 使用量（下で config の複製に付ける）

    def log(message: str, step: Optional[str] = None, **data) -> None:
        _emit(SupportEvent(type="log", step=step, message=message, data=data))

    def step_started(step: str, title: str, **data) -> None:
        usage.step = step
        _emit(SupportEvent(type="step", step=step, status="started", title=title, data=data))

    def step_finished(step: str, **data) -> None:
        usage.step = None
        _emit(SupportEvent(type="step", step=step, status="finished", data=data))

    def step_skipped(step: str, **data) -> None:
        _emit(SupportEvent(type="step", step=step, status="skipped", data=data))

    # 0. APIキーの存在チェック（未設定だと LLM 呼び出しで失敗する）
    if not os.getenv("ANTHROPIC_API_KEY"):
        _emit(SupportEvent(
            type="error",
            message="⚠️ ANTHROPIC_API_KEY が未設定です。.env に設定してください。",
        ))
        return None

    # ⚠️ get_config() はプロセス共有のシングルトンを返す。この関数は後段で
    # config.qdrant.allowed_collections / config.llm.prompt_addendum を
    # 業界プロファイルに合わせて書き換えるため、シングルトンをそのまま使うと
    # jobs.py がジョブごとに立てるワーカースレッド同士で値を奪い合う
    # （gov のリクエストが ec の検索スコープで走る等）。
    # リクエスト単位のディープコピーを作り、以降の生成物（planner/executor/
    # tools/verifier …）はすべてこのコピーを参照させる。
    config = copy.deepcopy(get_config())
    usage.limit_usd = cost_limit(config, "per_query_limit_usd")
    attach_usage_tracker(config, usage)

    # UI（ヘッダーのモデルセレクタ）からの上書き。指定が無ければ設定の既定値。
    #
    # ⚠️ **`light_model` は上書きしない。** 判定系（意図分類・情報なし判定・
    # RAG 適合性）は 2 値しか返さない定型判定で、上位モデルを当てても精度は
    # 変わらず単価だけ上がる（haiku と opus で 5 倍）。設定の軽量モデルを
    # そのまま使う（`gates.py::judge_model()` が読む経路）。
    # heavy_model も触らない — ""（空）のときは model へフォールバックする
    # 既存ロジックにより、選択したモデルへ自動で揃う。
    if model:
        if model not in get_selectable_models():
            raise ValueError(
                f"未対応のモデルです: {model}（選択可能: "
                f"{', '.join(get_selectable_models())}）"
            )
        config.llm.model = model

    # 「Web フォールバック OFF」（use_web=False）は**内部 RAG のみ**を意味する（画面の表記）。
    # ⑤ Web フォールバックを止めるだけでは足りない: ② Execute の executor は RAG スコア
    # 不足時などに自分で web_search を差し込む（実測 2026-10-04: OFF なのに無関係な
    # URL が出典に 9 件並んだ）。executor は `tools.disabled` を見て全経路で止める
    # （`Executor._web_search_allowed`）。リクエスト単位のコピーなので他ジョブへ漏れない。
    if not use_web:
        tools_cfg = getattr(config, "tools", None)
        if tools_cfg is not None:
            tools_cfg.disabled = [*(getattr(tools_cfg, "disabled", None) or []), "web_search"]

    tool_registry = create_tool_registry(config)
    planner = create_planner(config)
    executor = create_executor(config, tool_registry)
    # ⚠️ **executor と同じ検証器インスタンスを使う。**
    #
    # executor は実行の最後に `_blend_groundedness_confidence` の中で、
    # 同じ回答・同じソースを検証している。別インスタンスを立てると、直後の
    # ③ 根拠評価がまったく同じ判定をもう一度 LLM へ投げることになる
    # （実測 2026-08-30: 5.6 秒 + 7.0 秒。claim の分解結果 8 件も完全に一致で、
    # 2 回目に新しい情報は何も得られていない。起動ログにも
    # `GroundednessVerifier initialized` が 2 行出ていた）。
    #
    # インスタンスを共有すると `GroundednessVerifier` 内のメモが効き、2 回目は
    # LLM を呼ばずに同じ結果を返す。入力が異なる場合（⑤ の Web 回答検証）は
    # 従来どおり検証される。executor が検証器を持たない実装に差し替わっても
    # 動くよう、getattr でフォールバックする。
    verifier = getattr(executor, "groundedness_verifier", None) or \
        create_groundedness_verifier(config)
    agreement_calc = create_source_agreement_calculator(config)
    resolve_confirm: ConfirmFn = confirm or (lambda _req: AUTO_PROCEED)
    handler = create_intervention_handler(
        config,
        on_notify=lambda msg: log(f"   [intervention/notify] {msg}", step="action"),
        on_confirm=resolve_confirm,
        on_escalate=resolve_confirm,
    )
    th = config.confidence.thresholds

    # 判定系（意図分類・情報なし判定）が実際に使うモデル名。
    # ⚠️ `INTENT_MODEL` をそのままログに出さない。あれは verticals.py の
    # リテラル定数で、config（yml）経由で解決される実体と食い違いうる。
    # 表示と実体がずれると原因調査が空振りする。
    _judge_model = judge_model(config)

    # 意図分類器（二段判定の第 2 段）: キーワード候補が一致したときだけ呼ばれる。
    # 同一クエリへの分類は 1 回で済むようメモ化する（エスカレ判定とアクション判定で共有）。
    _raw_classify = create_intent_classifier(config)
    _intent_cache: Dict[str, Optional[Intent]] = {}

    def classify(q: str) -> Optional[Intent]:
        if q not in _intent_cache:
            _intent_cache[q] = _raw_classify(q)
            log(f"  [intent] 意図分類（{_judge_model}）: {_intent_cache[q] or '不明'}",
                step="gate", intent=_intent_cache[q])
        return _intent_cache[q]

    # 「情報なし回答」判定器（④' ゲートの第 2 段）: 候補句が一致したときだけ呼ばれる
    #
    # ⚠️ **判定失敗の理由を実行記録に残す。** 判定器は理由を stderr へ出すだけ
    # なので、emit 経由の実行ログ（UI・SSE）には「判定失敗」という結果しか
    # 残らず、なぜ失敗したのかを後から追えなかった。
    _judge_failure: Dict[str, Optional[str]] = {"kind": None, "detail": None}

    def _record_judge_failure(kind: str, detail: str) -> None:
        _judge_failure["kind"] = kind
        _judge_failure["detail"] = detail

    _raw_no_info_judge = create_no_info_judge(config, on_failure=_record_judge_failure)

    # 第 2 段が実際に呼ばれたか／その判定は何だったか。④' のログを正確にする
    # ために**判定そのもの**を見る（失敗コールバックの有無から推測しない）。
    _last_verdict: Dict[str, Any] = {"called": False, "value": None}

    def no_info_judge(q: str, a: str) -> Optional[bool]:
        _judge_failure["kind"] = _judge_failure["detail"] = None
        verdict = _raw_no_info_judge(q, a)
        _last_verdict["called"] = True
        _last_verdict["value"] = verdict
        label = {True: "no_info", False: "answered", None: "判定失敗"}[verdict]
        suffix = ""
        if verdict is None and _judge_failure["detail"]:
            suffix = f"（{_judge_failure['detail']}）"
        log(f"  [no-info] 実質回答判定（{_judge_model}）: {label}{suffix}",
            step="no_info", verdict=label,
            failure_kind=_judge_failure["kind"],
            failure_detail=_judge_failure["detail"])
        return verdict

    # 業界プロファイルの解決。
    # ⚠️ **適用（0-(B)）より先に解決する。** 0-(A) のスコープ判定が
    # `scope_description` / `out_of_scope_guidance` を読むため。
    # config への注入（検索スコープ・方針）は従来どおり 0-(B) で行う。
    profile = PROFILES.get(vertical) if vertical else None

    # =========================================================================
    # 0-(A) 質問の整理（LLM・毎回）→ 話題の選択
    # =========================================================================
    #
    # 設計: `backend/app/core/question_refiner.py`（モジュールの docstring）。
    #
    # **すべての問い合わせで軽量 LLM を 1 回呼び**、問い合わせを「話題 → 観点」に整理する。
    # 話題ごとに回答用の質問文（answer_question）、観点ごとに社内検索の文（search_query）と
    # Web 検索の語（web_query）ができ、① の計画はそれをそのまま使う
    # （`Planner.create_plan_for_topic`）。
    #
    # ⚠️ 2026-10-29 までは、接続語の部分一致か「？」2 個以上（`looks_like_multi_question`）の
    # ときだけ LLM で分解し、それ以外は問い合わせの文をそのまま社内検索・Web 検索・回答生成に
    # 渡していた。「その件の経緯を詳しく教えて」が前の行を指すことも解決されなかった。
    #
    # ⚠️ **整理に失敗したら元の文のまま進める**（`RefineResult.failed`）。前処理であって
    # ゲートではないので、ここで回答を止めない。
    original_query = query
    question_clusters: List[QuestionCluster] = []
    adopted_cluster_index: Optional[int] = None
    reconstructed_query: Optional[str] = None
    deferred_questions: List[str] = []
    out_of_scope_questions: List[str] = []

    step_started("analyze", "0-(A) 質問の整理（LLM）")
    refined = refine_question(query, config, profile)
    topics = refined.topics
    if refined.failed:
        log(f"  [refine] 質問の整理に失敗したため、元の文のまま進めます（{refined.reason}）",
            step="analyze")
    else:
        log(f"  [refine] 話題 {len(topics)} 件（{refined.elapsed_sec:.1f} 秒・{_judge_model}）",
            step="analyze")
        for i, topic in enumerate(topics, start=1):
            log(f"  [refine] 話題{i}: {topic.answer_question}", step="analyze")
            for aspect in topic.aspects:
                latest = "・最新情報を求める" if aspect.wants_latest_web else ""
                log(f"    観点「{aspect.name}」 社内検索: {aspect.search_query} ／ "
                    f"Web 検索語: {aspect.web_query}{latest}", step="analyze")

    # --- 担当範囲で分ける ---------------------------------------------------
    #
    # 範囲外の話題は**選択肢に出さない**。選ばせても答えは変わらず（生成側の SCOPE_POLICY が
    # 断る）、範囲外は「断って窓口案内」で返す（実測 2026-08-29 の「住民票 ＋ 明日の天気」）。
    # 担当範囲はプロファイルがあるときだけ判定する（基本版には担当範囲が無い）。
    # 判定できない話題（in_scope が null）は範囲内として扱う。全部が範囲外なら全部を範囲内に
    # 戻す（`split_by_scope`。判定の誤りで質問が丸ごと消えるのを防ぐ）。
    clusters = [(t.answer_question, []) for t in topics]
    in_scope_idx, out_scope_idx = split_by_scope(
        clusters,
        (lambda _mains: [t.in_scope is not False for t in topics]) if profile is not None else None,
    )
    out_of_scope_questions = [topics[i].answer_question for i in out_scope_idx]
    if out_of_scope_questions:
        log(f"  [refine] 担当範囲外（{profile.name if profile else '-'}）: "
            f"{' / '.join(out_of_scope_questions)} → 選択肢に出さず、"
            "断り＋窓口案内で返します", step="analyze")

    if len(in_scope_idx) == 1:
        adopted_cluster_index = in_scope_idx[0]
    else:
        # 範囲内の話題が複数 → 利用者に選ばせる（自動選定はしない）。
        options = [topics[i].answer_question for i in in_scope_idx]
        selection = resolve_confirm(InterventionRequest(
            level=InterventionLevel.CONFIRM,
            message="複数の質問が含まれています。先に回答する質問を選んでください。",
            question="どの質問に回答しますか？",
            reason="multi_question_selection",
            options=options,
            timeout_seconds=config.intervention.default_timeout,
        ))
        if not selection.should_continue:
            # 拒否・タイムアウト → **元の文のまま 1 つの質問として処理する**。
            # ここで escalate に倒さないのは、整理は前処理でありゲートではないため。
            # 選択できなかったことを理由に回答自体を諦めるのは過剰。
            reason = "タイムアウト" if selection.timeout_reached else "選択なし"
            log(f"  [refine] 話題の選択が得られませんでした（{reason}）→ "
                "元の文のまま 1 つの質問として処理します", step="analyze")
            topics = [original_as_topic(original_query)]
            clusters = [(original_query, [])]
            out_of_scope_questions = []
            adopted_cluster_index = 0
        elif selection.selected_option in options:
            adopted_cluster_index = in_scope_idx[options.index(selection.selected_option)]
        else:
            # 選択肢に無い値が返った（自動承認・想定外の入力）。
            # 先頭を採用し、残りは保留として必ず提示する（黙って落とさない）。
            log("  [refine] 選択が特定できないため先頭の話題を採用します", step="analyze")
            adopted_cluster_index = in_scope_idx[0]

    adopted_topic = topics[adopted_cluster_index]
    query = adopted_topic.answer_question
    if len(topics) > 1:
        question_clusters = [QuestionCluster(main=t.answer_question) for t in topics]
        # 🔴 保留 = **範囲内なのに今回は答えなかった**話題だけ。範囲外は混ぜない。
        deferred_questions = [
            q for q in deferred_main_questions(clusters, adopted_cluster_index)
            if q not in out_of_scope_questions
        ]
        log(f"  [refine] 採用: {query}", step="analyze")
        if deferred_questions:
            # 🔴 保留した質問は必ず出す。出さないと「片方が無言で落ちたのに支持率が高いので
            #    高信頼として提示される」事故と区別がつかない。
            log(f"  [refine] 保留した質問: {' / '.join(deferred_questions)}", step="analyze")
    if query != original_query:
        reconstructed_query = query
    step_finished(
        "analyze",
        refine_failed=refined.failed,
        refine_reason=refined.reason,
        elapsed_sec=round(refined.elapsed_sec, 2),
        topics=[t.model_dump() for t in topics],
        is_multi_question=len(topics) > 1,
        adopted_cluster_index=adopted_cluster_index,
        reconstructed_query=reconstructed_query,
        deferred_questions=deferred_questions,
        out_of_scope_questions=out_of_scope_questions,
    )

    # 業界プロファイル（--vertical）: しきい値・エスカレ語・アクション対応・本人確認を切り替え
    # （プロファイルの**解決**は 0-(A) の手前で済ませてある。適用はここから）
    notify_th = profile.notify_th if (profile and profile.notify_th is not None) else th.notify
    confirm_th = profile.confirm_th if (profile and profile.confirm_th is not None) else th.confirm

    # コアへの配線: 検索スコープ（rag_search の許可リスト）と業界方針（reasoning へ注入）。
    # tools は config への参照を保持しているため、ここでの設定が実行時に効く。
    # 注入する方針は build_prompt_addendum()（業界固有の方針＋共通の SCOPE_POLICY）。
    # 検索スコープが効くのは内部 RAG だけで、Web 検索にはドメイン制限が無いため、
    # 担当範囲外の話題を「回答しない」ことは生成側で担保する（verticals.SCOPE_POLICY）。
    # W-1: Web 検索は優先ドメインの「加点」でスコープを補強する（除外はしない。
    # 絞り込むと 0 件化 → 情報なし回答 → ④' の誤エスカレへ連鎖するため）。
    config.qdrant.allowed_collections = list(profile.collections) if profile else []
    # ⚠️ **担当範囲外の質問を生成側へ渡す。** 0-(A) はそれらを検索クエリから
    # 外している（外さないと検索の重心がボケる）。外したままだと生成側は
    # 範囲外の質問があったことすら知らず、利用者から見て「聞いたはずの片方が
    # 返答に出てこない」状態になる。検索は絞ったまま、質問文だけを渡して
    # **同じ回答の中で**断り＋窓口案内をさせる。
    config.llm.prompt_addendum = (
        profile.build_prompt_addendum() if profile else ""
    )
    # ⚠️ **断りの指示は【回答の構成ルール】の後ろへ置く。**
    # 以前は上の業務方針（参照情報の手前）に混ぜていたが、後段の
    # 【回答の構成ルール（最重要）】に負けて、モデルが断りを落とす事象が
    # 実測 2 回連続で起きた（2026-08-30 03:00 / 04:07）。最後に読ませる。
    config.llm.prompt_closing = (
        profile.build_closing_instruction(out_of_scope_questions) if profile else ""
    )
    config.web_search.preferred_domains = list(profile.preferred_domains) if profile else []

    scope_warning = _scope_warning(tool_registry, profile)

    if profile is not None:
        step_started(
            "profile", f"業界プロファイル: {profile.name}（--vertical {vertical}）",
            vertical=vertical, name=profile.name,
        )
        log(f"  検索スコープ: {', '.join(profile.collections) or '—'}"
            "（業界のコレクションが無ければ、業界の外は探さない）", step="profile")
        if scope_warning:
            log(f"  ⚠️ {scope_warning}", step="profile")
        log(f"  しきい値: notify={notify_th} / confirm={confirm_th} / 本人確認={profile.require_identity}",
            step="profile")
        if profile.prompt_addendum:
            log(f"  方針(reasoningへ注入): {profile.prompt_addendum}", step="profile")
        log("  スコープ方針: 担当範囲外の話題は回答せず窓口を案内（Web 検索は"
            "ドメイン制限が無いため生成側で担保）", step="profile")
        if out_of_scope_questions:
            log(f"  範囲外の質問を回答内で断るよう注入: "
                f"{' / '.join(out_of_scope_questions)}", step="profile",
                out_of_scope_questions=list(out_of_scope_questions))
        if profile.preferred_domains:
            log(f"  Web優先ドメイン: {', '.join(profile.preferred_domains)}"
                "（加点のみ・非一致も残す）", step="profile")
        step_finished(
            "profile",
            vertical=vertical, name=profile.name,
            collections=list(profile.collections),
            notify_th=notify_th, confirm_th=confirm_th,
            require_identity=profile.require_identity,
            prompt_addendum=profile.prompt_addendum,
            out_of_scope_questions=list(out_of_scope_questions),
            # ⚠️ **実際に注入した文字列**。`prompt_addendum` は業界固有の方針
            # だけで、SCOPE_POLICY も範囲外質問の指示も含まない。何が生成側へ
            # 渡ったかは、こちらを見ないと分からない。
            injected_prompt_addendum=config.llm.prompt_addendum,
            # 構成ルールの後ろへ置く最後の指示（担当範囲外の断り＋窓口案内）。
            injected_prompt_closing=config.llm.prompt_closing,
        )
    else:
        step_skipped("profile")

    # ① Plan
    step_started("plan", "① Plan（planner）")
    log(f"❓ 問い合わせ: {query}", step="plan")
    plan = planner.create_plan_for_topic(adopted_topic)
    for ps in plan.steps:
        log(f"  [plan] step{ps.step_id}: {ps.action}" + (f"（{ps.query}）" if ps.query else ""),
            step="plan")
    step_finished("plan", steps=len(plan.steps), complexity=plan.complexity)

    # ② Execute（内部 RAG → reasoning）
    step_started("execute", "② Execute（executor + tools: 内部RAG）")
    # 計画どおりに検索するか、Claude に検索を決めさせるか（ReAct）は `executor.react_enabled`
    if config.executor.react_enabled:
        log("  [react] 検索は Claude が結果を見ながら決めます", step="execute")
        executor.on_step_start = lambda s: log(
            f"  [react] {s.action}" + (f"「{s.query}」" if s.query else ""), step="execute")
    result = executor.execute(plan)
    internal_answer = result.final_answer or ""
    internal_citations = _collect_citations(result.step_results)
    # executor が実行した Web 検索と、その理由（社内検索のスコア不足・LLM が質問に合わないと判定・
    # 利用者が最新情報を求めた観点・社内検索の失敗など）。
    # ⚠️ 理由は executor の記録をそのまま出す。2026-10-30 までは出典に [Web] があるだけで
    #    「RAG スコア不足のため」と決め打ちで出しており、本当の理由を画面から追えなかった。
    web_searches = list(getattr(result, "web_searches", None) or [])
    used_web_in_execute = bool(web_searches) or any(
        c.startswith("[Web]") for c in internal_citations)
    for sr in result.step_results:
        log(f"  step{sr.step_id}: {sr.status} (sources={len(sr.sources)})", step="execute")
    for ws in web_searches:
        log(f"  [web] Web 検索「{ws.get('query')}」（理由: {ws.get('reason')}）", step="execute")
    step_finished(
        "execute",
        steps=[{"step_id": sr.step_id, "status": str(sr.status), "sources": len(sr.sources)}
               for sr in result.step_results],
        used_web=used_web_in_execute,
        web_searches=web_searches,
        citations=len(internal_citations),
    )

    # ③ 根拠評価（内部）
    #
    # 検証器には**出典本文**を渡す。出典識別子（ファイル名）だけを渡すと
    # 「情報源: gov_faq.csv」のようになり、どの主張も裏付けられず全て neutral
    # （支持率の分母 0）になって不当に escalate へ倒れてしまう。
    # 本文が取れない経路（legacy agent 等）では従来どおり出典ラベルで代替する。
    # ⑤ の Web 側が `_web_source_texts` で本文を渡しているのと同じ扱いに揃える。
    step_started("confidence", "③ Confidence（GroundednessVerifier: 内部回答の裏付け）")
    internal_source_texts = _collect_source_texts(result.step_results)
    verify_sources = internal_source_texts or [_citation_text(c) for c in internal_citations]
    gres = verifier.verify(query, internal_answer, verify_sources)
    if verbose:
        log(f"  [groundedness] 検証ソース={len(verify_sources)} 件"
            f"（{'本文' if internal_source_texts else '出典ラベル(fallback)'}）", step="confidence")
        log(f"  [groundedness] supported={gres.supported} / total={gres.total} / "
            f"contradiction={gres.has_contradiction} / verified={gres.verified}", step="confidence")
    log(f"  [groundedness] 支持率={gres.support_rate:.2f}"
        f"（判定可能 {gres.supported + gres.contradicted}/{gres.total} 主張）"
        f" / 出典数={len(internal_citations)}", step="confidence")
    # ⚠️ **矛盾と判定された主張は本文つきで出す。** 矛盾が 1 件でもあると
    # executor が answer_conf を 0.30 に cap するため、誤検知だと正しい回答の
    # 信頼度が不当に下がる。件数（contradicted=1）だけでは誤検知か本物かを
    # 後から判断できない。
    contradicted_claims = _contradicted_claims(gres)
    for claim in contradicted_claims:
        log(f"  [groundedness] 矛盾と判定された主張: {claim}", step="confidence")
    step_finished(
        "confidence",
        support_rate=gres.support_rate,
        supported=gres.supported, contradicted=gres.contradicted, total=gres.total,
        verified=gres.verified, has_contradiction=gres.has_contradiction,
        citations=len(internal_citations),
        contradicted_claims=contradicted_claims,
    )

    # ④ 回答ゲート（内部）＋ プロファイルのエスカレ語による強制エスカレ
    step_started("gate", "④ 回答ゲート（notify/confirm しきい値＋強制エスカレ＋救済）")
    decision, warning = _answer_gate(
        gres.support_rate, gres.verified, len(internal_citations), notify_th, confirm_th,
        has_contradiction=gres.has_contradiction,
    )
    if decision == "answer" and gres.has_contradiction:
        log("  [gate] 根拠検証で矛盾と判定された主張がある → 未確認の注記を付けて回答", step="gate")
    # エスカレ語は利用者が書いた**原文**で照合する。`query` は 0-(A) の LLM が書き直した回答用の
    # 質問文で、言い換えで原文の語が消える（「落ちています」→「利用できない」）・原文に無い語が
    # 入ることがある（tests/test_keyword_gates_use_original_text.py）。
    forced_escalate, matched_kw, _intent = _should_force_escalate(original_query, profile, classify)
    if forced_escalate:
        decision, warning = "escalate", False
        log(f"  [profile] エスカレ語 '{matched_kw}'（意図={_intent or '不明'}）を検知 → "
            f"有人対応へ（{profile.name}）", step="gate")
    elif matched_kw is not None:
        log(f"  [profile] エスカレ語候補 '{matched_kw}' は FAQ 質問（意図=question）→ "
            "誤検知抑止・通常フローを継続", step="gate")

    # ④-救済: 出典付き・非「情報なし」・矛盾なしの内部回答が、groundedness を
    # 「肯定できなかった」というだけで escalate に落ち、⑤ の Web 二次生成で
    # 「情報なし」回答に化けて ④' で誤エスカレするのを防ぐ（ec「返金ポリシー」で
    # 顕在化）。範囲外の「情報なし」回答は除外され従来どおり escalate（saas 等）。
    rescued = False
    if _should_rescue_unaffirmed(
        decision, forced_escalate, gres.has_contradiction,
        len(internal_citations), internal_answer, query, no_info_judge,
    ):
        decision, warning = "answer", True
        rescued = True
        log("  [gate] groundedness の裏付けは弱いが矛盾なし・出典付きの実質回答 → "
            "answer（未確認注記）として維持し、無駄な Web 二次生成・誤エスカレを回避", step="gate")
    step_finished(
        "gate",
        decision=decision, warning=warning,
        forced_escalate=forced_escalate, matched_keyword=matched_kw,
        intent=_intent, rescued=rescued,
        notify_th=notify_th, confirm_th=confirm_th,
    )

    support = SupportResult(
        answer=internal_answer,
        citations=internal_citations,
        groundedness=gres.support_rate,
        groundedness_decided=gres.supported + gres.contradicted,
        decision=decision,
        warning=warning,
        used_web=used_web_in_execute,
        vertical=vertical,
        overall_confidence=result.overall_confidence,
    )

    # ⑤ Web フォールバック（内部が escalate かつ 強制エスカレでない場合のみ・v2）
    #
    # executor が Web 検索済みの場合、内部回答は既に Web の結果も使って
    # 生成されている。内部ゲートで escalate になる主因は
    # groundedness 検証が出典ラベル（URL 文字列）にしか当たらないことなので、
    # 回答を作り直す（reasoning 再実行）のではなく、内部回答を本文スニペットで
    # **再検証だけ**行う（重複していた Web 検索→推論の 2 周目を省略。
    # 1 ケースあたり十数秒〜の短縮）。
    if decision == "escalate" and use_web and not forced_escalate:
        step_started("web", "⑤ Web フォールバック（tools.web_search → reasoning → 相互検証）")
        reuse_internal = used_web_in_execute and bool(internal_answer)
        if reuse_internal:
            log("  executor が Web 検索済み → 内部回答を再利用し、"
                "本文スニペットで再検証のみ実施（重複推論を省略）", step="web")
        else:
            log("  内部ナレッジの根拠が不足 → Web で裏取りを試みます", step="web")
        # 観点ごとの Web 検索語で検索し、結果をつなぐ（社内検索用の文や回答用の質問文は
        # 検索エンジン向きではない）。同じ語は 1 回だけ検索する。
        web_output = None
        for web_query in dict.fromkeys(a.web_query for a in adopted_topic.aspects):
            web_res = tool_registry.execute("web_search", query=web_query)
            if web_res and web_res.success and web_res.output:
                web_output = [*(web_output or []), *web_res.output]

        if web_output:
            if reuse_internal:
                web_answer = internal_answer
            else:
                web_reason = tool_registry.execute("reasoning", query=query, sources=web_output)
                web_answer = (web_reason.output or "") if (web_reason and web_reason.success) else ""
            web_citations = _web_citations(web_output)
            log(f"  [web] {len(web_citations)} 件の出典を取得", step="web")

            gres_web = verifier.verify(query, web_answer, _web_source_texts(web_output))
            agreement: Optional[float] = None
            contradiction = gres_web.has_contradiction
            # 相互検証は「独立に生成した 2 つの回答」の比較。再利用時は
            # 同一回答の比較になり無意味（常に一致）なのでスキップする。
            if not reuse_internal and internal_answer and web_answer:
                agreement = agreement_calc.calculate([internal_answer, web_answer])
                if agreement < confirm_th:
                    contradiction = True
                log(f"  [相互検証] 内部×Web 一致度={agreement:.2f} / 矛盾={contradiction}", step="web")

            w_decision, w_warning = _answer_gate(
                gres_web.support_rate, gres_web.verified, len(web_citations),
                notify_th, confirm_th, has_contradiction=gres_web.has_contradiction,
            )
            g_rate, g_decided = _pick_groundedness(gres, gres_web)
            support = SupportResult(
                answer=web_answer if w_decision == "answer" else internal_answer,
                citations=_merge_citations(internal_citations, web_citations),
                groundedness=g_rate,
                groundedness_decided=g_decided,
                decision=w_decision,
                warning=w_warning,
                used_web=True,
                web_reused=reuse_internal,
                source_agreement=agreement,
                contradiction=contradiction,
                vertical=vertical,
                overall_confidence=result.overall_confidence,
            )
            step_finished(
                "web",
                web_reused=reuse_internal, citations=len(web_citations),
                decision=w_decision, warning=w_warning,
                support_rate=gres_web.support_rate,
                agreement=agreement, contradiction=contradiction,
            )
        else:
            log("  [web] 有効な検索結果が得られませんでした", step="web")
            support.used_web = True
            step_finished("web", web_reused=False, citations=0, decision=support.decision)
    else:
        # ⚠️ decision=="answer" を「内部回答で確定」と言い切らない。executor が
        # 動的 Web 検索へフォールバックしていると、確定した回答の出典は Web で
        # あって内部ナレッジではない（実測「明日の東京の天気は？」: RAG 0 件・
        # 出典 9 件すべて Web なのに「内部回答で確定」と表示された）。
        if decision == "answer":
            skip_reason = ("Web 検索の結果も使って確定（executor が Web 検索を実施済み）"
                           if used_web_in_execute else "内部回答で確定")
        elif forced_escalate:
            skip_reason = "強制エスカレ"
        else:
            skip_reason = "Web フォールバック無効"
        step_skipped("web", reason=skip_reason)

    # ④' 「情報なし回答」検知ゲート（docs/vertical_spec_review.md の残課題①）:
    # 誠実な「見つかりませんでした」型の回答は出典・支持率を伴ってゲートを
    # answer で通過してしまう（範囲外質問で顕在化）。二段判定で実質回答か
    # を確かめ、情報なしなら有人対応へ倒す。
    if support.decision == "answer" and support.answer:
        step_started("no_info", "④' 情報なし回答検知ゲート（定型句候補→軽量LLM の二段判定）")
        # 出典が Web のみ（社内コレクション根拠ゼロ）の回答は、候補句がなくても
        # ④' 判定を必須にする（out-of-scope × 動的 Web 検索の answer 化対策）
        web_only = bool(support.citations) and all(
            c.startswith("[Web]") for c in support.citations
        )
        no_info, marker = _detect_no_info_answer(
            query, support.answer, no_info_judge, force_judge=web_only,
        )
        # ⚠️ **「判定が得られなかった」を「answered と判定された」と書かない。**
        judged = _last_verdict["called"]
        verdict_missing = judged and _last_verdict["value"] is None
        if no_info:
            trigger = f"候補句 '{marker}'" if marker is not None else "出典が Web のみ"
            log(f"  [gate] 情報なし回答を検知（{trigger}）→ 有人対応へエスカレーション", step="no_info")
            support.decision = "escalate"
            support.warning = False
            support.no_info_detected = True
        elif verdict_missing:
            # ここへ来るのは marker なし（＝ web_only だけがトリガ）のとき。
            # force_judge は「判定せよ」というトリガであって判定結果ではないので、
            # 判定が無いまま Web のみを理由にエスカレはしない。
            log("  [gate] 出典が Web のみだが第 2 段の判定が得られなかった "
                "→ Web のみを理由にはエスカレせず回答を維持", step="no_info")
        elif judged:
            trigger = f"情報なし候補句 '{marker}' はあるが" if marker is not None else "出典が Web のみだが"
            log(f"  [gate] {trigger}実質回答（answered）→ 回答を維持", step="no_info")
        step_finished("no_info", no_info=no_info, marker=marker, web_only=web_only,
                      verdict_missing=verdict_missing)
    else:
        step_skipped("no_info")

    # LLM 代の上限で呼び出しを止めた実行は、生成か検証のどこかが欠けている。途中までの材料で
    # 「回答してよい」と判定されることがあるので、ここで必ず有人へ回す。
    if usage.limited:
        log(f"  [cost] LLM 代が上限 ${usage.limit_usd:.2f} に達し、途中で止めました → 有人対応へ",
            step="gate")
        support.decision = "escalate"
        support.warning = False

    # 登録した文書に AI への命令が書かれていたら、その文書は信用できないので有人へ回す。
    # 根拠検証は「資料に書いてあるか」しか見ないので、偽の内容でも合格してしまう。
    support.scope_warning = scope_warning
    web_notes, internal_notes = _injection_notes(tool_registry, result.step_results)
    support.security_notes = web_notes + internal_notes
    for note in support.security_notes:
        log(f"  [security] ⚠️ {note}", step="gate")
    if internal_notes:
        support.injection_detected = True
        support.decision = "escalate"
        support.warning = False

    # ⑥ アクション（v3）: 本人確認 → HITL（CONFIRM）→ バックエンド実行
    action_done = False
    # 段階 B: 承認を待たずに保存して終わるとき、承認ダイアログの値と ⑥ の情報（それ以外は None）
    deferred: Optional[Dict[str, Any]] = None
    deferred_action: Optional[Dict[str, Any]] = None
    if do_action:
        # アクション語も原文で照合する（④ の強制エスカレと同じ理由）
        action = _decide_action(original_query, support.decision, profile, classify)
        if action is not None:
            backend = create_action_backend(dry_run=dry_run)
            require_identity = bool(profile and profile.require_identity)
            step_started(
                "action",
                f"⑥ Action（本人確認 → intervention CONFIRM → ActionTool[{backend.name}]）",
                action_type=action.action_type,
                args=action.args,
                requires_confirmation=action.requires_confirmation,
                backend=backend.name,
                dry_run=dry_run,
                require_identity=require_identity,
            )
            log(f"  [action] 種別={action.action_type}（要承認={action.requires_confirmation}）",
                step="action")
            support.action = action
            identity_verifier = (
                create_identity_verifier(dry_run=dry_run) if require_identity else None
            )

            def _defer(decision: ActionDecision) -> str:
                """承認を待たずに、承認ダイアログに出す値だけを取っておく（段階 B）。

                ダイアログの文・選択肢・期限は、今の承認（`handler.handle`）と同じものにしたいので、
                同じ設定で作った handler に要求を作らせ、受け取るだけで答えない。
                """
                nonlocal deferred
                captured: List[InterventionRequest] = []

                def _capture(request: InterventionRequest) -> InterventionResponse:
                    captured.append(request)
                    return InterventionResponse(action=InterventionAction.CANCEL)

                create_intervention_handler(config, on_confirm=_capture).handle(decision)
                request = captured[0]
                deferred = {
                    "message": request.message,
                    "level": str(request.level.value),
                    "reason": request.reason,
                    "options": request.options,
                    "confidence_score": request.confidence_score,
                    "timeout_seconds": request.timeout_seconds,
                }
                return PENDING_ACTION_MESSAGE.format(action_type=action.action_type)

            support.action_result = _perform_action(
                action, handler, backend,
                identity_verifier=identity_verifier, identity=identity,
                emit_log=lambda msg: log(msg, step="action"),
                defer=_defer if defer_action is not None else None,
            )
            support.identity_checked = require_identity
            log(f"  [action] {support.action_result}", step="action")
            if deferred is not None:
                deferred_action = {
                    "action": asdict(action),
                    "dry_run": dry_run,
                    "backend": backend.name,
                    "identity_checked": require_identity,
                }
            else:
                step_finished(
                    "action",
                    action_type=action.action_type,
                    backend=backend.name,
                    dry_run=dry_run,
                    identity_checked=require_identity,
                    result_message=support.action_result,
                )
            action_done = True
    if not action_done:
        step_skipped("action")

    # KPI 計測用メタデータ（eval/vertical が参照）
    support.forced_escalate = forced_escalate
    support.intent = _intent_cache.get(query)

    # 0-(A) の結果。**両方の SupportResult 生成経路（内部確定・⑤ Web 経由）を
    # 通ったあとにここで一括で載せる。** 生成側に足すと片方だけ埋まる。
    # 単一質問では既定値のまま（is_multi_question=False / 空リスト）。
    support.is_multi_question = bool(question_clusters)
    support.question_clusters = question_clusters
    # 話題が 1 つなら選んでいないので None（単一質問の既定値のまま）
    support.adopted_cluster_index = adopted_cluster_index if question_clusters else None
    # 🔴 再構成後クエリと保留質問は、複数質問だったときは必ず載せる。
    #    利用者が「何を質問として解釈され、何が保留されたか」を検証できないと、
    #    片方の質問が黙って落ちた状態と区別できない（§5.4）。
    support.reconstructed_query = (
        reconstructed_query if reconstructed_query != original_query else None
    )
    support.deferred_questions = deferred_questions
    # 範囲外と判定した主質問。断り＋窓口案内を UI が添える。
    support.out_of_scope_questions = out_of_scope_questions
    support.out_of_scope_guidance = (
        profile.out_of_scope_guidance if (profile and out_of_scope_questions) else ""
    )
    # 🔴 **断りが回答本文に無ければここで足す。**
    #
    # 生成側へは「同じ回答の中で断れ」と方針で渡してあるが、従うかはモデル次第。
    # 実測 2026-08-29（同一の注入）: Anthropic は断ったが、姉妹リポジトリの
    # ローカル LLM は住民票にだけ答えて天気に触れなかった。
    # 「聞いたはずの片方が返答に出てこない」のは利用者から見て事故なので、
    # プロバイダに依存せず必ず出るようにする。
    #
    # ⚠️ ゲートの**後**で足す。groundedness も ④' 情報なし検知も、モデルが
    # 生成した内容だけを見るべきで、こちらが後付けした定型文で判定を動かさない。
    # ⚠️ 追記の**前**に見る。後から足した定型文は出典を書き写した証拠にならない。
    #
    # 回答本文で引用していない Web 出典を表示から外す（`drop_uncited_web_citations`）。
    # ゲートは済んでいるので判定には影響しない。実測 2026-10-04: 本文が「Web 結果は
    # 無関係なので使っていない」と書いているのに、無関係な URL が 9 件並んでいた。
    shown = drop_uncited_web_citations(support.citations, support.answer)
    if len(shown) != len(support.citations):
        log(f"  [出典] 回答で引用していない Web 出典 {len(support.citations) - len(shown)} 件を"
            "表示から外しました", step="gate")
        support.citations = shown
    if not answer_cites_sources(support.answer, support.citations):
        # ゲートではない（回答は止めない）。構成ルール 4「出典行をそのまま
        # 書き写す」にモデルが従わなかったことを**見えるようにする**だけ。
        # 実測 2026-08-30: 前回まで本文にあった「出典: gov_faq.csv」が消えた。
        # 出典セクションは別に出るので実害は小さいが、揺れが見えないと
        # プロンプトの効き目を評価できない。
        log("  [出典] 回答本文が出典に触れていません"
            f"（出典 {len(support.citations)} 件は別枠で表示されます）",
            step="gate")

    support.answer = ensure_out_of_scope_notice(
        support.answer, out_of_scope_questions, support.out_of_scope_guidance,
        links=(profile.out_of_scope_links if profile else None),
    )

    support.usage = usage.summary()
    log(f"  [usage] {format_usage(support.usage)}")
    if deferred is not None and deferred_action is not None and defer_action is not None:
        # 段階 B: result は承認のあとで resume_support_action() が出す
        defer_action({**deferred_action, "intervention": deferred,
                      "result": result_to_dict(support)})
        return support
    _emit(SupportEvent(type="result", data=result_to_dict(support)))
    return support
