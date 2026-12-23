# core/intervention_bridge.py - HITL 非同期ブリッジ ドキュメント

**Version 1.7** | 最終更新: 2026-12-23

> **本書の位置づけ**: `backend/app/core/intervention_bridge.py`（HITL 承認の非同期ブリッジ）の **IPO リファレンス**。
> 引くための文書であり、**設計の「なぜ」と処理の流れは上位の文書が正本**である。
>
> | 知りたいこと | 参照先 |
> |---|---|
> | **機構の正本**（承認の往復・タイムアウト＝安全側） | [`core_process_flow.md` §3.2](core_process_flow.md) |
> | CONFIRM の API 契約 | [`README_backend_api.md` §4.2](../../api/docs/README_backend_api.md) |
> | 文書全体の地図 | [`README_backend_app.md`](../../docs/README_backend_app.md) |

---

## 目次

1. [概要](#概要)
2. [アーキテクチャ構成図](#1-アーキテクチャ構成図)
3. [モジュール構成図](#2-モジュール構成図)
4. [クラス・関数一覧表](#3-クラス関数一覧表)
5. [クラス・関数 IPO詳細](#4-クラス関数-ipo詳細)
   - [使用例](#41-使用例)
6. [設定・定数](#5-設定定数)
7. [使用例](#6-使用例)
8. [エクスポート](#7-エクスポート)
9. [変更履歴](#8-変更履歴)
10. [付録: 依存関係図](#付録-依存関係図)

---

## 概要

`backend/app/core/intervention_bridge.py` は、**HITL（Human-in-the-Loop）↔ フロントエンド承認の
非同期ブリッジ**を提供するモジュール。`grace.intervention.InterventionHandler` の `on_confirm` /
`on_escalate` は**同期コールバック**（`InterventionRequest → InterventionResponse`）だが、Web 化では
パイプラインをワーカースレッドで実行し、CONFIRM に達したら次の 3 段で解決する:

1. `intervention` イベントを SSE ストリームへ流す（フロントはモーダル表示）
2. `POST /api/support/confirm/{job_id}` の応答が来るまで `threading.Event` で待つ
3. タイムアウトしたら**安全側＝実行せずエスカレーション**（CANCEL + `timeout_reached=True`）

**この部品で待つのは、次の 3 つである**（2026-12-21〜）。

| 承認待ち | この部品で待つか | 再起動したら |
|---|:--:|---|
| GRACE-Support 0-(A) の話題の選択 | ✅ | 中断（何も実行しない） |
| GRACE-Review ⑦ のアクション | ✅ | 中断（同上） |
| データ管理のコレクションの作り直し・削除 | ✅ | 中断（同上） |
| **GRACE-Support ⑥ のアクション** | ❌ | 期限内なら承認できる |

GRACE-Support ⑥ は、承認待ちを保存してスレッドを終え、応答が来てから ⑥ だけを閉じる（`JobManager._park` / `_resume`。[`job_store.md`](job_store.md) §4.5）。
`POST /confirm` は同じ口で、`JobManager.confirm()` がまず `InterventionBridge.resolve()` を試し、無ければ ⑥ の承認待ちを探す。

CLI 版の自動承認（`AUTO_PROCEED`）は Web 側へ持ち込まない（受け入れ条件 §5-2）。

### 主な責務

- ワーカースレッド側の同期リゾルバ（承認が来るまでブロック）の提供（`resolver`）
- CONFIRM 到達時の `intervention` イベント発行（waiting / resolved / timeout）
- API 側からの承認/拒否の注入（`resolve`）
- タイムアウト時の安全側フォールバック（実行せずエスカレーション）

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 同期リゾルバ | `intervention_bridge.py` | `InterventionBridge.resolver` を handler へ渡す |
| 2 | 承認注入 | `intervention_bridge.py` | `InterventionBridge.resolve`（API 側から） |
| 3 | イベント発行 | `core/support_agent.py`（SupportEvent） | waiting/resolved/timeout を emit |
| 4 | HITL 型 | `grace` | `InterventionRequest` / `InterventionResponse` / `InterventionAction` |

### 主要機能一覧

| 機能 | 説明 |
|------|------|
| `PendingIntervention` | 応答待ちの CONFIRM/ESCALATE（dataclass） |
| `InterventionBridge` | 1 ジョブ分の HITL 承認待ちを仲介 |
| `InterventionBridge.resolver()` | ワーカーから呼ぶ同期リゾルバ（ブロック） |
| `InterventionBridge.resolve()` | API から承認/拒否を注入 |
| `InterventionBridge.pending`（property） | 応答待ちの有無 |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph WORKER["ワーカースレッド"]
        CORE["run_support_agent_core()"]
        HANDLER["InterventionHandler（on_confirm）"]
    end

    subgraph MODULE["core/intervention_bridge.py"]
        BRIDGE["InterventionBridge"]
        PEND["PendingIntervention（threading.Event）"]
    end

    subgraph API["API イベントループ"]
        CONFIRM["POST /confirm/{job_id}"]
        SSE["SSE ストリーム"]
    end

    CORE --> HANDLER
    HANDLER --> BRIDGE
    BRIDGE --> PEND
    BRIDGE --> SSE
    CONFIRM --> BRIDGE
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class CORE,HANDLER,BRIDGE,PEND,CONFIRM,SSE default
style WORKER fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style API fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. ワーカーが CONFIRM に達し、handler が `resolver(request)` を呼ぶ（ブロック開始）
2. `resolver` が `PendingIntervention` を作り、`intervention`(waiting) イベントを SSE へ emit
3. フロントがモーダルで承認/拒否 → `POST /confirm` → `resolve(intervention_id, approve)`
4. `resolve` が `threading.Event` をセット → `resolver` が応答を返し `intervention`(resolved) を emit
5. タイムアウト時は `intervention`(timeout) を emit し、CANCEL + `timeout_reached=True` を返す

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph CONST["定数"]
        DCT["DEFAULT_CONFIRM_TIMEOUT"]
    end

    subgraph DATA["データ"]
        PI["PendingIntervention（ready: Event / response）"]
    end

    subgraph BRIDGE["InterventionBridge"]
        INIT["__init__()"]
        PENDP["pending（property）"]
        RESOLVER["resolver()（ワーカー側・ブロック）"]
        RESOLVE["resolve()（API 側・注入）"]
    end

    CONST --> RESOLVER
    RESOLVER --> PI
    RESOLVE --> PI
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class DCT,PI,INIT,PENDP,RESOLVER,RESOLVE default
style CONST fill:#1a1a1a,stroke:#fff,color:#fff
style DATA fill:#1a1a1a,stroke:#fff,color:#fff
style BRIDGE fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | バージョン | 用途 |
|-----------|-----------|------|
| `threading` | 標準 | `Event` / `Lock`（承認待ちの同期） |
| `uuid` | 標準 | intervention ID 生成 |
| `dataclasses` | 標準 | `PendingIntervention` |
| `grace` | - | `InterventionAction` / `InterventionRequest` / `InterventionResponse` |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `backend.app.core.support_agent` | `SupportEvent`（intervention イベントの発行） |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

#### PendingIntervention（dataclass）

| メソッド | 概要 |
|---------|------|
| （dataclass） | intervention_id / request / ready(Event) / response |

#### InterventionBridge

| メソッド | 概要 |
|---------|------|
| `__init__(emit, timeout_seconds)` | emit とタイムアウトを保持 |
| `pending`（property） | 応答待ちの `PendingIntervention` |
| `resolver(request)` | ワーカーから呼ぶ同期リゾルバ（ブロック） |
| `resolve(intervention_id, approve)` | API から承認/拒否を注入 |

### 3.2 関数一覧

モジュールレベル関数はない。

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| # | パターン | いつ使うか | 例 |
|---|---------|-----------|----|
| 1 | **基本**: 承認待ちと注入（ワーカー ⇔ API） | HITL の往復を確かめる | 4.1.1 |
| 2 | タイムアウト時は安全側へ倒れる | 承認が来ないときの振る舞いを確かめる | 4.1.2 |

> 📝 **確かめ方（2026-10-11）**: 4.1.1・4.1.2 はすべて `PYTHONPATH=. python3 <例>.py` で実行し、出力が記載どおりであることを確かめた。

#### 4.1.1 基本的なワークフロー（承認待ちと注入）

ワーカースレッドは `resolver` で**同期的にブロック**し、API 側は `resolve()` で
応答を注入する。この非同期⇔同期の変換が本モジュールの仕事。

```python
import threading, time
from backend.app.core.intervention_bridge import InterventionBridge
from grace import InterventionRequest
from grace.confidence import InterventionLevel

events = []
bridge = InterventionBridge(emit=events.append, timeout_seconds=5.0)

# 1. ワーカー側: resolver が応答（または timeout）までブロックする
def worker():
    req = InterventionRequest(level=InterventionLevel.CONFIRM,
                              message="チケットを起票しますか？")
    resp = bridge.resolver(req)
    print(f"worker: approved={resp.action}")

t = threading.Thread(target=worker); t.start()
time.sleep(0.3)

# 2. API 側: 待機中の介入を見て、承認を注入する
p = bridge.pending
print(f"pending: {p.request.message}")
print(f"resolve: {bridge.resolve(p.intervention_id, approve=True)}")
t.join()

# 3. emit は「承認待ち」と「解決済み」の 2 回発火する
print(f"emit された type: {[e.type for e in events]}")

# 出力例:
# pending: チケットを起票しますか？
# resolve: True
# worker: approved=InterventionAction.PROCEED
# emit された type: ['intervention', 'intervention']
```

#### 4.1.2 タイムアウト時は安全側へ倒れる

`timeout_seconds` を過ぎると `resolver` は**拒否相当**（`CANCEL`）を返して抜ける。
承認が得られないまま副作用を実行しないための既定であり、
API 側から `resolve()` が来なくてもワーカーは必ず終了する。

```python
import time
from backend.app.core.intervention_bridge import InterventionBridge
from grace import InterventionRequest
from grace.confidence import InterventionLevel

events = []
bridge = InterventionBridge(emit=events.append, timeout_seconds=0.5)

# resolve() を呼ばずに放置すると、0.5 秒後に resolver が戻る
t0 = time.time()
resp = bridge.resolver(InterventionRequest(level=InterventionLevel.CONFIRM,
                                           message="チケットを起票しますか？"))
print(f"{time.time() - t0:.1f}s action={resp.action} timeout_reached={resp.timeout_reached}")
print([(e.type, e.status) for e in events])
print("pending:", bridge.pending)
# タイムアウトの後に届いた承認は効かない（待機中の介入が無い）
print("late resolve:", bridge.resolve(events[0].data["intervention_id"], approve=True))

# 実行結果:
# 0.5s action=InterventionAction.CANCEL timeout_reached=True
# [('intervention', 'waiting'), ('intervention', 'timeout')]
# pending: None
# late resolve: False
```

> 📌 API の `POST /confirm` はこのとき `not_waiting` を返す（`JobManager.confirm()`）。画面は承認モーダルを閉じ、結果の表示を待つ。


### 4.2 PendingIntervention クラス

**概要**: フロントエンドの応答待ちの CONFIRM/ESCALATE を表す dataclass。

```python
PendingIntervention(
    intervention_id: str,
    request: InterventionRequest,
    ready: threading.Event = <new Event>,
    response: Optional[InterventionResponse] = None,
)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `intervention_id` | str | - | 承認識別子（uuid 12桁） |
| `request` | InterventionRequest | - | HITL 要求（message / level / options 等） |
| `ready` | threading.Event | 新規 Event | 応答到着の通知フラグ |
| `response` | Optional[InterventionResponse] | None | 注入された応答 |

| 項目 | 内容 |
|------|------|
| **Input** | `intervention_id`, `request`, `ready`, `response` |
| **Process** | 値を保持（`ready` で待機・通知） |
| **Output** | `PendingIntervention` |

**戻り値例**:
```python
PendingIntervention(intervention_id="9f8e7d6c5b4a", request=<InterventionRequest>)
```

```python
# 使用例（resolver 内部）
pending = PendingIntervention(intervention_id=uuid.uuid4().hex[:12], request=request)
```

### 4.3 InterventionBridge クラス

1 ジョブ分の HITL 承認待ちを仲介する。ワーカー側は `resolver` を handler に渡し、API 側は
`resolve()` で応答を注入する。

#### コンストラクタ: `__init__`

**概要**: emit コールバックとタイムアウトを保持し、内部状態を初期化する。

```python
InterventionBridge(
    emit: Callable[[SupportEvent], None],
    timeout_seconds: Optional[float] = None,
)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `emit` | Callable[[SupportEvent], None] | - | intervention イベントの発行先（通常 `job.emit`） |
| `timeout_seconds` | Optional[float] | None | 承認待ちタイムアウト（None なら request/既定にフォールバック） |

| 項目 | 内容 |
|------|------|
| **Input** | `emit`, `timeout_seconds` |
| **Process** | `_emit` / `_timeout` / `_lock` / `_pending=None` を設定 |
| **Output** | `InterventionBridge` |

**戻り値例**:
```python
# 内部状態: _pending=None, _timeout=None
```

```python
# 使用例
bridge = InterventionBridge(emit=job.emit)
```

#### メソッド: `resolver`

**概要**: ワーカースレッドから呼ばれる同期リゾルバ。承認が来るまでブロックし、タイムアウト時は
安全側（CANCEL + timeout_reached）を返す。

```python
def resolver(self, request: InterventionRequest) -> InterventionResponse
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `request` | InterventionRequest | - | HITL 要求 |

| 項目 | 内容 |
|------|------|
| **Input** | `request` |
| **Process** | 1. `PendingIntervention` 生成・`_pending` 設定<br>2. timeout を解決し `intervention`(waiting) を emit<br>3. `ready.wait(timeout)` でブロック<br>4. 未応答/タイムアウト→`intervention`(timeout) emit → CANCEL+timeout_reached<br>5. 応答あり→`intervention`(resolved) emit → response 返却 |
| **Output** | `InterventionResponse`: 承認（PROCEED）/拒否（CANCEL）/タイムアウト（CANCEL+timeout_reached） |

**戻り値例**:
```python
InterventionResponse(action=InterventionAction.PROCEED)                    # 承認
InterventionResponse(action=InterventionAction.CANCEL, timeout_reached=True)  # タイムアウト
```

```python
# 使用例（core への配線）
handler = create_intervention_handler(config, on_confirm=bridge.resolver, on_escalate=bridge.resolver)
```

#### メソッド: `resolve`

**概要**: API 側から承認/拒否を注入する。対象が待機中でなければ False。

```python
def resolve(self, intervention_id: str, approve: bool) -> bool
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `intervention_id` | str | - | 対象 intervention ID |
| `approve` | bool | - | True=PROCEED / False=CANCEL |

| 項目 | 内容 |
|------|------|
| **Input** | `intervention_id`, `approve` |
| **Process** | 1. ロック下で `_pending` を確認、ID 不一致/なしなら False<br>2. `response` を PROCEED/CANCEL で設定し `ready.set()`<br>3. True を返す |
| **Output** | `bool`: 注入成功なら True、待機中でなければ False |

**戻り値例**:
```python
True   # 承認/拒否を注入できた
False  # 対象が待機中でない（タイムアウト済み等）
```

```python
# 使用例（JobManager.confirm 経由）
ok = bridge.resolve(intervention_id, approve=True)
```

---

## 5. 設定・定数

### 5.1 DEFAULT_CONFIRM_TIMEOUT

```python
DEFAULT_CONFIRM_TIMEOUT = 300
```

| 定数名 | 値 | 説明 |
|-------|----|------|
| `DEFAULT_CONFIRM_TIMEOUT` | 300（秒） | 承認待ちの既定タイムアウト。`grace.config` の `intervention.default_timeout`（既定 300 秒）や `request.timeout_seconds` より優先度の低いフォールバックとしてのみ使う |

> 📝 **タイムアウト解決順**: `self._timeout`（コンストラクタ指定）→ `request.timeout_seconds` → `DEFAULT_CONFIRM_TIMEOUT`。

---

## 6. 使用例

### 6.1 基本的なワークフロー

```python
from backend.app.core.intervention_bridge import InterventionBridge

# ジョブごとにブリッジを生成（emit は SSE へ配線）
bridge = InterventionBridge(emit=job.emit)

# ワーカー: handler に resolver を渡す（core 内部で行われる）
# handler = create_intervention_handler(config, on_confirm=bridge.resolver, ...)

# API: 承認を注入
bridge.resolve(intervention_id="9f8e7d6c5b4a", approve=True)
```

---

## 7. エクスポート

`__all__` 定義はない。`jobs.py` が `InterventionBridge` を import する。

```python
# 公開シンボル（明示的 __all__ はなし）
PendingIntervention, InterventionBridge, DEFAULT_CONFIRM_TIMEOUT
```

---

## 8. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | — | 初版作成（PendingIntervention / InterventionBridge の IPO ドキュメント） |
| 1.1 | 2026-09-15 | **§4.1「使用例」を新設**（2026-09-15）。ドキュメント規約 `a_class_method_md_format.md` §6.1 が IPO 詳細セクションの冒頭に必須としている代表ワークフローが欠落していた。ワーカーの承認待ちと API からの注入、タイムアウト時に安全側へ倒れることの 2 本を追加し、**実行して出力を確認した**（外部依存が要る例はその旨を明記）。旧 §4.1〜§4.2 は §4.2〜§4.3 へ繰り下げ |
| 1.2 | 2026-09-16 | 3 階建て再編（`reference/` へ移設）に伴い、冒頭へ**位置づけと上位文書への導線**を追加した |
| 1.3 | 2026-10-11 | `backend/docs/reference/core_intervention_bridge.md` から移した（`a_cross_doc_md_format.md` §1.1.2。リンクを付け替えた）。§4.1.2 を断片から実行できる例へ作り直した（0.5 秒でタイムアウト → CANCEL・遅れた承認は効かない）。パターンの表を追加 |
| 1.4 | 2026-10-12 | backend/docs/ の横断文書の廃止（2026-10-12）に追随し、参照先を backend/app/docs/README_app.md・backend/app/api/docs/README_api.md・backend/app/core/docs/core_process_flow.md などへ付け替えた |
| 1.5 | 2026-10-14 | 索引の改名（frontend/docs/README.md → README_frontend.md、README_api.md → README_backend_api.md、README_core.md → README_backend_core.md）に合わせて参照を付け替えた |
| 1.6 | 2026-10-14 | 索引の改名（backend/app/docs/README_app.md → README_backend_app.md）に合わせて参照を付け替えた |
| 1.7 | 2026-12-23 | GRACE-Support ⑥ の承認がこの部品で待たなくなったこと（保存して待つ。2026-12-21〜）と、今もこの部品で待つ 3 つを概要に足した |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    BRIDGE["core/intervention_bridge.py"]

    subgraph STD["標準ライブラリ"]
        TH["threading"]
        UU["uuid"]
        DC["dataclasses"]
    end

    subgraph GRACEPKG["grace"]
        IA["InterventionAction"]
        IREQ["InterventionRequest"]
        IRESP["InterventionResponse"]
    end

    subgraph INTERNAL["backend.app.core"]
        AGENT["support_agent（SupportEvent）"]
    end

    BRIDGE --> TH
    BRIDGE --> UU
    BRIDGE --> DC
    BRIDGE --> IA
    BRIDGE --> IREQ
    BRIDGE --> IRESP
    BRIDGE --> AGENT
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class BRIDGE,TH,UU,DC,IA,IREQ,IRESP,AGENT default
style STD fill:#1a1a1a,stroke:#fff,color:#fff
style GRACEPKG fill:#1a1a1a,stroke:#fff,color:#fff
style INTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```
