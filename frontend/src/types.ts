// バックエンド（backend/app/schemas.py）と対応する型定義。

export type Decision = 'answer' | 'escalate';

/** SSE（/api/support/stream/{job_id}）で届く進捗イベント。 */
export interface SupportEvent {
  seq?: number;
  /** イベント発生時刻（サーバ時計・エポック秒）。`done` では実行の完了時刻。 */
  ts?: number;
  /**
   * `done` イベントだけが持つ、ジョブの**受付時刻**（サーバ時計・エポック秒）。
   * `state/elapsed.ts::applyServerEvent` が所要時間の起点に使う。
   */
  started_at?: number | null;
  type: 'step' | 'log' | 'intervention' | 'result' | 'error' | 'done';
  step?: string | null;
  status?: string | null;
  title?: string;
  message?: string;
  data?: Record<string, unknown>;
}

export interface ActionRequestInfo {
  action_type: string;
  args: Record<string, unknown>;
  requires_confirmation: boolean;
}

/**
 * 1 つの主質問と、それに従属する関連質問のまとまり（複数質問クエリの採用単位）。
 * 設計: backend/app/core/docs/core_process_flow.md §1.6
 */
export interface QuestionCluster {
  main: string;
  related: string[];
}

/** SupportResult（backend/app/core/support_agent.py）の JSON 表現。 */
/** LLM 使用量の集計 1 行（全体・モデル別・ステップ別で共通）。 */
export interface LlmUsageTotals {
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cost_usd: number;
  llm_sec: number;
}

/** 1 リクエスト分の LLM 使用量（grace/usage.py::UsageTracker.summary()）。 */
export interface LlmUsage extends LlmUsageTotals {
  unpriced_calls: number;
  failed_calls: number;
  failures: string[];
  /** LLM 代の上限（null = 上限なし）。 */
  limit_usd: number | null;
  /** 上限のために止めた呼び出しがあったか。 */
  limited: boolean;
  by_model: Record<string, LlmUsageTotals>;
  by_step: Record<string, LlmUsageTotals>;
}

export interface SupportResult {
  answer: string | null;
  citations: string[];
  groundedness: number;
  groundedness_decided: number;
  decision: Decision;
  warning: boolean;
  used_web: boolean;
  source_agreement: number | null;
  contradiction: boolean;
  action: ActionRequestInfo | null;
  action_result: string | null;
  vertical: string | null;
  overall_confidence: number;
  intent: string | null;
  forced_escalate: boolean;
  identity_checked: boolean;
  no_info_detected: boolean;
  web_reused: boolean;

  // --- 複数質問クエリ（backend/app/core/docs/core_process_flow.md §1.6）---------------
  // ⚠️ すべて optional。単一質問では既定値のまま返るため、これらを参照しない
  //    既存コンポーネントの挙動は変わらない。
  is_multi_question: boolean;
  question_clusters: QuestionCluster[];
  adopted_cluster_index: number | null;
  /** 再構成後の質問文。原文とは別に保持され、利用者が解釈を検証できる。 */
  reconstructed_query: string | null;
  /** 採用しなかった主質問。UI に必ず表示すること（§5.4）。 */
  deferred_questions: string[];
  /**
   * 担当範囲外と判定した主質問。**`deferred_questions` と混ぜない。**
   * 保留は「範囲内だが今回は答えていない」、こちらは「範囲外なので答えない」で、
   * 利用者に伝えるべきことが違う（後者には窓口案内を添える）。
   */
  out_of_scope_questions: string[];
  /** 範囲外の質問へ添える窓口案内（業界プロファイル由来）。無ければ空文字。 */
  out_of_scope_guidance: string;
  /** 業界のナレッジが Qdrant に無いときの警告（P-09）。無ければ空文字。古い応答では undefined。 */
  scope_warning?: string;
  /** AI への命令のような文が見つかったときの警告。この項目が無い古い応答では undefined。 */
  security_notes?: string[];
  /** 登録した文書に見つかったため、有人へ回したか。 */
  injection_detected?: boolean;
  /** LLM の使用量。この項目が無い古い応答では undefined。 */
  usage?: LlmUsage | null;
}

/** GET /api/models の 1 要素（ヘッダーのモデルセレクタ用）。 */
export interface ModelChoice {
  id: string;
  /** $/1K tokens。単価差（haiku < sonnet < opus）を画面に出すために使う。 */
  input_price: number;
  output_price: number;
  /** コンテキスト長 / 1 応答の出力上限（tokens）。 */
  context_window: number;
  max_output: number;
}

/**
 * GET /api/model。サーバーが既定として使うモデルの**解決後**の値。
 *
 * ⚠️ フロントに既定値を焼き付けないこと。`config/grace_config.yml` を変えた
 * ときに画面と実挙動がずれる。
 */
export interface ModelInfo {
  model: string;
  /** 判定系（意図分類・情報なし判定・RAG 適合性）に使う軽量モデル。 */
  light_model: string;
  /** 論理層の上位モデル。''（空）= model と同じ。 */
  heavy_model: string;
  /**
   * データ準備側の既定。**エージェントの既定（`model`）とは別物**で、
   * チャンク化は軽量モデルを使う。データ管理タブの「（既定値: …）」には
   * こちらを出す（`model` を出すと実際に走るモデルと違う名前になる）。
   */
  chunking_model: string;
  qa_model: string;
  /**
   * 検索・Qdrant 登録に使う Embedding（サーバーの `config.py::ModelConfig`）。
   * 選択の対象外。データ管理タブ「③ Qdrant 登録」の注記に実名を出すためだけに使う。
   */
  embedding_model: string;
  embedding_dims: number;
}

export interface VerticalInfo {
  id: string;
  name: string;
  collections: string[];
  escalate_keywords: string[];
  action_map: Record<string, string>;
  require_identity: boolean;
  notify_th: number | null;
  confirm_th: number | null;
  prompt_addendum: string;
}

/** HITL CONFIRM の承認待ち（intervention イベントの data）。 */
export interface InterventionInfo {
  intervention_id: string;
  message: string;
  reason?: string | null;
  options?: string[] | null;
  confidence_score?: number | null;
  timeout_seconds?: number;
}

export interface QueryParams {
  query: string;
  vertical: string | null;
  /** 使用する LLM。未選択（null）は既定値。GET /api/models の選択肢から 1 つ。 */
  model: string | null;
  dry_run: boolean;
  use_web: boolean;
  do_action: boolean;
  verbose: boolean;
  /**
   * 本人確認の識別子（CLI の --identity KEY=VALUE 相当）。
   * 実際に照合されるのは require_identity のプロファイル（ec）かつ
   * dry_run=false かつ SUPPORT_IDENTITY_FILE 設定時のみ。
   */
  identity?: Record<string, string> | null;
}

// ===========================================================================
// GRACE-Review（文書レビュー）
//
// SSE のイベント形式は Support と同一なので `SupportEvent` を共用する。
// 異なるのは result の型だけ（backend/app/schemas.py の Review 節と 1:1）。
// ===========================================================================

export type Severity = 'high' | 'medium' | 'low';
export type FindingStatus = 'confirmed' | 'review_required' | 'suppressed';

/** 検査単位。start/end は**原文**の文字オフセット（ハイライト用）。 */
export interface Segment {
  segment_id: string;
  text: string;
  start: number;
  end: number;
  kind: string;
}

/** 1 件の指摘（指摘カード 1 枚）。 */
export interface ReviewFinding {
  finding_id: string;
  segment_id: string;
  excerpt: string;
  start: number;
  end: number;

  rule_id: string;
  rule_title: string;
  category: string;
  law: string;
  article: string;

  message: string;
  suggestion: string;

  severity: Severity;
  confidence: number;
  citations: string[];

  status: FindingStatus;
  forced: boolean;
  suppress_reason: string | null;
  web_checked: boolean;
}

export interface FindingSummary {
  high: number;
  medium: number;
  low: number;
  confirmed: number;
  review_required: number;
  suppressed: number;
}

/** ReviewResult（backend/app/core/review_agent.py）の JSON 表現。 */
export interface ReviewResult {
  document_title: string;
  ruleset: string | null;
  segments: Segment[];
  findings: ReviewFinding[];
  summary: FindingSummary;
  used_web: boolean;
  action: ActionRequestInfo | null;
  action_result: string | null;
  segments_total: number;
  rules_evaluated: number;
  detected_raw: number;
  rescued: number;
  forced_high: number;
  truncated: boolean;
  /** 検査を操作しようとする文が見つかったときの警告。この項目が無い古い応答では undefined。 */
  security_notes?: string[];
  /** 判定しなかった項目などの知らせ。この項目が無い古い応答では undefined。 */
  review_notes?: string[];
  /** LLM の使用量。この項目が無い古い応答では undefined。 */
  usage?: LlmUsage | null;
}

export interface RuleSetInfo {
  id: string;
  name: string;
  collections: string[];
  rule_count: number;
  always_check_count: number;
  laws: string[];
  critical_keywords: string[];
  action_map: Record<string, string>;
  notify_th: number;
  confirm_th: number;
  prompt_addendum: string;
  /** 表記が別ページにあるときに判定しない項目の名前。空ならチェックを出さない。 */
  separate_page_rules: string[];
}

export interface ReviewParams {
  document: string;
  document_title: string;
  ruleset: string | null;
  /** 使用する LLM。未選択（null）は既定値。GET /api/models の選択肢から 1 つ。 */
  model: string | null;
  use_web: boolean;
  do_action: boolean;
  dry_run: boolean;
  verbose: boolean;
  /** 特商法の表記が別ページにある（別ページに置ける項目を判定しない）。 */
  separate_page: boolean;
}

// ===========================================================================
// データ準備パイプライン（チャンキング → Q/A 生成 → Qdrant 登録 → コレクション管理）
//
// backend/app/schemas.py の同名クラスと 1:1。エージェント 2 種とは別系統で、
// 「データを準備する」側の型。
// ===========================================================================

/** GET /api/qdrant/health。**Qdrant が落ちていても 200** が返る。 */
export interface QdrantHealth {
  available: boolean;
  message: string;
  url: string | null;
  collections_count: number | null;
}

/** GET /api/qdrant/collections の 1 要素。 */
export interface CollectionInfo {
  name: string;
  points_count: number;
  status: string;
}

/**
 * GET /api/qdrant/collections/{name}。
 * `vector_size` / `distance` は Named vectors 構成だと object になりうるため unknown。
 */
export interface CollectionDetail {
  name: string;
  points_count: number;
  vectors_count: number | null;
  indexed_vectors: number | null;
  status: string;
  vector_size: unknown;
  distance: unknown;
  sources: Record<string, CollectionSource>;
  sample_size: number;
  error: string | null;
}

/** payload の source を集計した 1 件（`fetch_collection_source_info`）。 */
export interface CollectionSource {
  sample_count: number;
  method: string;
  domain: string;
  estimated_total?: number;
  percentage?: number;
}

/**
 * GET /api/qdrant/collections/{name}/points。
 * **payload のキーはコレクションごとに違う**ため列は固定できない。
 * `columns` の順で `rows` を描画する。
 */
export interface CollectionPoints {
  name: string;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  limit: number;
}

export interface InputFileInfo {
  name: string;
  /** 'ディレクトリ名/ファイル名' 形式。絶対パスは返らない */
  path: string;
  size: number;
  /** UNIX epoch 秒（Python の st_mtime） */
  modified: number;
  suffix: string;
}

export interface InputFileListResponse {
  dir: string;
  allowed_dirs: string[];
  files: InputFileInfo[];
}

/** POST /api/chunking/run（CLI 引数と 1:1）。 */
export interface ChunkingParams {
  input_file: string;
  output_dir: string;
  /**
   * チャンク化に使う LLM。**未選択ならキーごと省略する**（`?`）。
   * 空文字を送るとサーバー側の `Field(default=...)` が働かず 422 になる。
   */
  model?: string;
  workers: number;
  block_size: number;
  text_column: string | null;
  max_rows: number | null;
  combine_rows: boolean;
  resume: string | null;
  verbose: boolean;
}

/**
 * POST /api/qa/generate。
 * 入力は**チャンク済み CSV**（`/api/chunking/run` の出力）。承認は発生しない。
 */
export interface QaParams {
  input_file: string;
  output_dir: string;
  /** Q/A 生成に使う LLM。未選択ならキーごと省略する（ChunkingParams と同じ）。 */
  model?: string;
  max_docs: number | null;
  /** ⚠️ true にするなら Celery ワーカーが起動していること。 */
  use_celery: boolean;
  /** 表示用（ログ）。実際の並列数は Celery ワーカー起動時の -c で決まる。 */
  concurrency: number;
  analyze_coverage: boolean;
  verbose: boolean;
}

/**
 * POST /api/qdrant/register。
 * ⚠️ `recreate: true` は既存コレクションを削除して作り直す（要承認）。
 */
export interface RegisterParams {
  input_file: string;
  collection: string;
  recreate: boolean;
  batch_size: number;
  embed_workers: number;
  text_col: string | null;
  domain: string | null;
  max_docs: number | null;
  provider: string;
  normalize_filename: boolean;
  create_ui_csv: boolean;
  ui_output_dir: string;
  verbose: boolean;
}

/** データ準備ジョブの種別。SSE のステップ ID 集合がこれで決まる。 */
export type DataJobKind = 'chunking' | 'qa' | 'register' | 'delete';

/**
 * データ準備ジョブの結果。**種別によって形が違う**ため、
 * バックエンドは素の dict で返し `kind` で判別させる。
 */
export interface DataJobResult {
  kind: DataJobKind;
  // chunking
  input_file?: string;
  output_file?: string;
  chunks?: number;
  chars?: number;
  model?: string;
  // qa（input_file / model は chunking と共用）
  qa_csv?: string | null;
  qa_json?: string | null;
  qa_count?: number;
  coverage_rate?: number | null;
  total_chunks?: number | null;
  // register
  collection?: string;
  registered?: boolean;
  points?: number;
  points_before?: number;
  recreate?: boolean;
  // delete
  deleted?: string[];
  failed?: string[];
  missing?: string[];
  total_points?: number;
  // 共通（承認されなかった場合）
  cancelled?: boolean;
  reason?: string;
}

/**
 * GET /api/data/result/{job_id}。
 * ジョブが存在するかの確認（再購読前のチェック）にも使う。
 */
export interface DataJobStatusResponse {
  job_id: string;
  kind: string;
  status: 'running' | 'completed' | 'failed';
  result: DataJobResult | null;
  /** 実行開始時刻（サーバ時計・エポック秒）。旧バックエンドでは undefined。 */
  created_at?: number | null;
  /** 実行完了時刻（サーバ時計・エポック秒）。実行中は null。 */
  finished_at?: number | null;
}
