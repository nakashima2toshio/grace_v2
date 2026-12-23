# job_store.py - ジョブと承認待ちの保存・再開 ドキュメント

**Version 1.4** | 最終更新: 2026-12-23

> **本書の位置づけ**: `backend/app/core/job_store.py`（新規）と、それを使う `jobs.py`・`support_agent.py`・`main.py`・画面のつなぎ直しをまとめた文書。
> 仕様書（v1.0・直下 `docs/job_persistence_spec.md`）として許可をいただき、実装したあと、ここへ移して実装に合わせた。
> `jobs.py` そのものの IPO は [`jobs.md`](jobs.md)、⑥ の承認の流れの全体は [`core_process_flow.md`](core_process_flow.md) を引く。

> **確かめたこと**
>
> | 項目 | 確かめ方 | 該当箇所 |
> |---|---|---|
> | 再起動しても結果が読める・実行中は中断になる・⑥ の承認待ちは再起動をまたぐ | `tests/test_job_store.py`（18 件・スタブ・費用 $0） | §5.2 |
> | 直す前のコードでは落ちる | `jobs.py`・`support_agent.py`・`main.py` を master の版に戻して流すと、17 件中 15 件が落ちた（通った 2 件は、`JobStore` だけを見る #10 と、保存先なしでも承認が今どおり動くことを見る互換のテスト） | §5.2 |
> | 既存の承認の往復（承認・拒否・2 回目は `not_waiting`）が変わらない | `tests/test_api.py` を変えずに、新しい流れで通した | §4.5 |
> | 使用例の出力 | 動かして確かめた（スタブ・費用 $0） | §8.1 |
> | 実際の画面（タブ切替・再読み込み・⑥ の承認中の再起動） | **まだ見ていない**。試すと AI 代が 1 回分かかる（§5.1） | §3 |

---

## 目次

- [概要](#概要)
- [1. アーキテクチャ構成図](#1-アーキテクチャ構成図)
- [2. モジュール構成図](#2-モジュール構成図)
- [3. 使い方（利用者から見て変わること）](#3-使い方利用者から見て変わること)
- [4. 前の持ち方と、いまの持ち方（重点解説）](#4-前の持ち方と-いまの持ち方重点解説)
- [5. 確かめ方と費用（重点解説）](#5-確かめ方と費用重点解説)
- [6. 作った範囲（重点解説）](#6-作った範囲重点解説)
- [7. クラス・関数一覧表](#7-クラス関数一覧表)
- [8. クラス・関数 IPO詳細](#8-クラス関数-ipo詳細)
- [9. 設定・定数](#9-設定定数)
- [10. エクスポート](#10-エクスポート)
- [11. 変更履歴](#11-変更履歴)
- [付録: 依存関係図](#付録-依存関係図)

---

## 概要

ジョブ（GRACE-Support・GRACE-Review・データ管理の 1 回の実行）は、以前はメモリにしか無く、サーバーが再起動すると、実行中のものも完了したものも消えた。
`./run_dev.sh` は `uvicorn --reload` で起動するので、`.py` を保存するたびに再起動する。承認待ちも同じで、スレッドを止めて最大 5 分待ち、再起動すると消えた。

これを 2 段階で直した（2026-12-21）。

- **段階 A（保存）**: ジョブの記録・進捗・結果を SQLite に保存する。再起動しても結果を読める。実行中だったジョブは「再起動で中断」と記録し、何も実行しない。画面は、タブの切り替えやページの再読み込みのあとにつなぎ直す。
- **段階 B（承認からの再開）**: GRACE-Support ⑥ のアクションの承認だけ、スレッドを止めて待つのをやめた。実行するアクションを保存してスレッドを終え、承認が来たら ⑥ だけを続きから実行する（AI は呼び直さない）。期限内なら、再起動をまたいでも承認できる。

長く走るエージェントの「中断 → 保存 → 再開」（durable execution）の考え方である。LangGraph の checkpointer と interrupt、Anthropic の Managed Agents がセッションを保存するのと同じ形を、GRACE の小さな範囲で作った。

### 主な責務

- ジョブの記録・進捗（イベント）・結果を、SQLite のファイルへ書き込む
- 再起動のあと、保存したジョブを読み出して、結果と進捗を返す
- 再起動の時点で実行中だったジョブを「中断」として閉じる（何も実行しない）
- GRACE-Support ⑥ の承認待ちを、アクションごと保存してスレッドを終える
- 承認が来たら、保存したアクションを 1 回だけ実行する（期限切れ・拒否なら実行しない）
- 画面で、実行中のジョブを覚えておき、タブ切替・再読み込みのあとにつなぎ直す

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|---|---|---|
| 1 | 保存 | `job_store.JobStore` | 標準ライブラリの `sqlite3`。ファイルは `logs/jobs.sqlite3`（git の対象外） |
| 2 | 読み出し | `JobStore.load()` ＋ `JobManager.get()` | メモリに無ければ保存から組み立て、以後は同じものを返す |
| 3 | 中断として閉じる | `JobStore.recover()` ＋ `JobManager.recover()` | `main.py` の lifespan が起動時に 1 回呼ぶ |
| 4 | 承認待ちの保存 | `support_agent.run_support_agent_core(defer_action=...)` ＋ `JobManager._park()` ＋ `JobStore.save_checkpoint()` | 本人確認は保存の前に済ませる |
| 5 | 1 回だけ実行 | `JobManager._take_parked()` ＋ `JobStore.take_checkpoint()` ＋ `support_agent.resume_support_action()` | 取り出しと削除を 1 回で行うので、2 回承認しても 2 回は実行しない |
| 6 | つなぎ直し | `frontend/src/state/activeJobs.ts` ＋ `SupportPanel.tsx`・`ReviewPanel.tsx` | `sessionStorage`（ブラウザのタブごと）に `job_id` を置く |

### 主要機能一覧

| 機能 | 段階 | 説明 |
|---|---|---|
| 再起動しても結果が見える | A | 完了したジョブの結果と進捗を、再起動のあとも `GET /result`・SSE で返す |
| 中断の記録 | A | 再起動のとき実行中だったジョブは `failed` にし、「再起動で中断しました」のイベントを足す |
| つなぎ直し | A | GRACE-Support（基本版・業界版）・GRACE-Review も、タブ切替・再読み込みのあとに進捗と承認ダイアログを出し直す |
| 承認からの再開 | B | GRACE-Support ⑥ の承認待ちは、スレッドを使わずに待つ。再起動をまたいでも、期限内なら承認できる |
| 二重実行の防止 | B | 同じ承認を 2 回送っても、アクションは 1 回しか実行しない |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph Caller["呼び出し側"]
        UI["画面<br>SupportPanel / ReviewPanel / DataJobPanel"]
        API["API<br>api/support.py / review.py / data.py"]
        MAIN["main.py<br>起動時に recover()"]
    end
    subgraph Target["対象（本書）"]
        JM["jobs.JobManager<br>メモリ上のジョブと承認待ち"]
        JS["job_store.JobStore<br>保存・読み出し・中断・承認待ち"]
        SA["support_agent<br>⑥ の保存と再開"]
    end
    subgraph External["外部"]
        DB["logs/jobs.sqlite3"]
        BE["support_actions<br>アクションの実行先"]
        SS["ブラウザの sessionStorage"]
    end
    UI --> API
    UI --> SS
    API --> JM
    MAIN --> JM
    JM --> JS
    JM --> SA
    JS --> DB
    SA --> BE
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class UI,API,MAIN,JM,JS,SA,DB,BE,SS default
style Caller fill:#1a1a1a,stroke:#fff,color:#fff
style Target fill:#1a1a1a,stroke:#fff,color:#fff
style External fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー（段階 B: 承認待ちのあいだに再起動したとき）

```mermaid
%%{ init: { "theme": "base", "themeVariables": {
  "background": "#000000", "mainBkg": "#000000",
  "textColor": "#ffffff", "lineColor": "#ffffff",
  "actorBkg": "#000000", "actorTextColor": "#ffffff",
  "actorLineColor": "#ffffff", "noteBkgColor": "#000000",
  "noteTextColor": "#ffffff", "noteBorderColor": "#ffffff" } } }%%
sequenceDiagram
    participant U as "画面"
    participant J as "JobManager"
    participant S as "support_agent"
    participant D as "JobStore（SQLite）"
    U->>J: POST /api/support/query
    J->>S: _support_runner → run_support_agent_core（defer_action つき）
    S-->>J: DeferredAction（⑥ のアクション・ダイアログの値・⑥ 以外の結果）
    J->>D: save_checkpoint（期限つき）
    J-->>U: intervention（waiting）
    Note over J: ワーカースレッドはここで終わる
    Note over J,D: サーバーが再起動する
    J->>D: recover()（期限内なので承認待ちのまま・見張りを付け直す）
    U->>J: GET /api/support/result → stream（つなぎ直し）
    J-->>U: 保存したイベントを先頭から（承認ダイアログが出る）
    U->>J: POST /api/support/confirm（承認）
    J->>D: take_checkpoint（取り出して消す）
    J->>S: resume_support_action（新しいスレッド）
    S-->>U: intervention（resolved）→ action 完了 → result → done
```

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph Store["job_store.py"]
        JSC["JobStore"]
        SJ["StoredJob"]
        SC["StoredCheckpoint"]
        RR["RecoverReport"]
    end
    subgraph Jobs["jobs.py"]
        JMC["JobManager<br>store・_parked を持つ"]
        JOB["Job<br>emit / finish が保存も行う"]
        RS["RecoverSummary"]
    end
    subgraph Support["support_agent.py"]
        PA["_perform_action<br>defer"]
        DA["DeferredAction"]
        RSA["resume_support_action"]
    end
    JMC --> JSC
    JOB --> JSC
    JSC --> SJ
    JSC --> SC
    JSC --> RR
    JMC --> RS
    JMC --> DA
    JMC --> RSA
    PA --> DA
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class JSC,SJ,SC,RR,JMC,JOB,RS,PA,DA,RSA default
style Store fill:#1a1a1a,stroke:#fff,color:#fff
style Jobs fill:#1a1a1a,stroke:#fff,color:#fff
style Support fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| パッケージ | 用途 | 追加か |
|---|---|---|
| `sqlite3`（標準ライブラリ） | 保存 | 追加なし（新しいパッケージは入れていない） |
| `json`（標準ライブラリ） | 引数・結果・イベントを文字列にする | 追加なし |

### 2.3 内部依存モジュール

| モジュール | 使い方 |
|---|---|
| `backend/app/core/jobs.py` | `JobManager` が `JobStore` を持ち、書き込みと読み出しを任せる。⑥ の承認待ちはメモリ（`_parked`）と保存の両方に置く |
| `backend/app/core/intervention_bridge.py` | 変えていない。段階 B の対象外の承認（0-(A)・Review ⑦・データ管理）は今どおりここで待つ。`DEFAULT_CONFIRM_TIMEOUT` を期限の予備に使う |
| `backend/app/core/support_agent.py` | ⑥ の承認待ちを保存する入口（`defer_action`）と、再開の関数（`resume_support_action`）を足した |
| `support_actions.py` | 再開のとき `create_action_backend(dry_run=保存した値)` で実行先を作り直す。変えていない |
| `backend/app/main.py` | lifespan で起動時に `job_manager.recover()` を呼ぶ |

---

## 3. 使い方（利用者から見て変わること）

### 3.1 再起動しても、終わった結果が見える（段階 A）

以前は、`.py` を保存して backend が再起動すると、画面の結果は残っていても、`GET /api/support/result/{job_id}` は 404 になった。
いまは、再起動のあとも同じ `job_id` で結果と進捗を返す。保存するのは新しい順に 50 件（メモリに置く数 `MAX_FINISHED_JOBS` と同じ）。

### 3.2 タブを切り替えても、ページを再読み込みしても、続きが見える（段階 A）

1. 「GRACE-Support」タブで問い合わせを送る。
2. 実行中に「データ管理」タブへ移る（またはページを再読み込みする）。
3. 「GRACE-Support」タブへ戻る。

以前は、手順 3 で画面が空に戻り、裏で走っているジョブは見えなかった。承認待ちに来ても誰にも見えないまま、5 分で「実行せず有人へ」になった。
いまは、手順 3 で進捗のタイムラインが先頭から出直し、承認待ちなら承認ダイアログが出る。終わっていれば結果が出る。

- 覚えておく場所は、ブラウザの `sessionStorage`（ブラウザのタブごと。タブを閉じると消える）。基本版・業界版・Review・データ管理（4 つ）を別々に覚える。
- GRACE-Review は、指摘のハイライトに元の文書が要る（API の結果には文書が入っていない）ので、**文書と題名も `sessionStorage` に置く**。容量を超えて書けないときはメモリだけで覚える（タブ切替では戻るが、再読み込みでは戻らない）。
- 2026-12-23 からは、**開いていたタブと入力欄の内容も戻る**（注文番号・メールアドレスは除く。[`tabMemory.md`](../../../../frontend/docs/state/tabMemory.md)・[`formMemory.md`](../../../../frontend/docs/state/formMemory.md)）。手順 3 でタブを開き直す必要は無い。
- ジョブが見つからない（50 件を超えて消えた・保存ファイルを消した）ときは、覚えていた `job_id` を捨てて、空の画面から始める。

### 3.3 GRACE-Support ⑥ の承認を待っているあいだに再起動したとき（段階 B）

⑥ の承認を求めるのは、副作用のある実行先のときだけである。画面の「dry-run」は**既定で OFF** なので、Webhook の URL を設定していなければ
「擬似実行」（外へは何も送らない）になり、承認ダイアログが出る（「dry-run」を ON にすると承認を求めないので、変化は見えない）。

1. 「GRACE-Support」タブで、業界 saas・dry-run OFF のまま「ログインしようとするとエラーが出ます」のような問い合わせを送る
   （saas は「エラー」「不具合」「バグ」で `create_ticket` になる。ec は本人確認の台帳 `SUPPORT_IDENTITY_FILE` が無いとアクションまで進まないので、試すには向かない）。
2. 承認ダイアログが出たら、何も押さずに backend を再起動する（`.py` を保存するなど）。
3. 画面がつなぎ直すと、承認ダイアログがもう一度出る。
4. 「承認」を押すと、⑥ だけが実行されて結果が出る。AI は呼び直さないので、費用は増えない。

| 押したもの | 結果（以前と同じ文） |
|---|---|
| 承認 | アクションを実行した結果（擬似実行なら「'create_ticket' を擬似実行しました…」） |
| 拒否 | 「アクション 'create_ticket' はキャンセルされました」 |
| 期限（5 分）まで押さない | 「承認待ちがタイムアウトしたため 'create_ticket' は実行せず、有人対応へエスカレーションします」 |
| 2 回押す（2 つの画面から） | 1 回目だけが効く。2 回目は `not_waiting`（実行しない） |

期限は `intervention.default_timeout`（300 秒）で、**承認待ちに入った時刻から**数える。再起動しても延びない。
承認ダイアログに出る秒数は、承認待ちに入ったときの値（300 秒）のままで、再起動で減った残りは出ない（`intervention` イベントの `data.deadline` に期限の時刻はある）。

> ⚠️ 段階 B では、承認ダイアログが出るのが ⑥ の手前ではなく**回答の組み立てが終わったあと**になる。⑥ 以外の処理（出典の整理・使用量の集計など）を先に済ませてから保存するためで、
> その間は数ミリ秒である。画面に届くイベントの種類と順序（`intervention` waiting → resolved / timeout → ⑥ の finished → `result` → done）は以前と同じ。

### 3.4 そのほかの承認待ち・実行中に再起動したとき（段階 A）

次の承認待ちは段階 B の対象外で、再起動したら「中断」になる。何も実行しない。

| 承認待ち | 再起動したとき |
|---|---|
| GRACE-Support 0-(A) の話題の選択 | 中断（`failed`）。もう一度送り直す |
| GRACE-Review ⑦ のアクション | 中断（`failed`）。実行しない |
| データ管理の登録（作り直し）・削除の確認 | 中断（`failed`）。登録も削除もしない |

承認待ちでなく、実行の途中だったジョブも中断になる。タイムラインの最後に「❌ サーバーが再起動したため、この実行は中断しました。もう一度実行してください。」が出る。

> ⚠️ データ管理の登録・チャンク化が**途中まで進んでいた**場合、途中までの出力（ファイル・Qdrant の点）は残る。以前の「実行中に止まった」と同じで、元へ戻す処理はしない。
> Q/A 生成を Celery で流していた場合、ワーカー側のタスクは動き続ける（以前と同じ）。

### 3.5 保存したものを消したいとき

保存ファイルは `logs/jobs.sqlite3` の 1 つだけである（WAL のため、動いているあいだは `jobs.sqlite3-wal`・`jobs.sqlite3-shm` も並ぶ）。backend を止めてから、これらを消せばよい（消すと、過去の結果はすべて見えなくなる）。
保存したくないときは、環境変数 `GRACE_JOB_DB` を空にして起動する（§9）。

---

## 4. 前の持ち方と、いまの持ち方（重点解説）

### 4.1 前の持ち方（2026-12-21 より前）

| 対象 | 前 | 場所 |
|---|---|---|
| ジョブ | `JobManager._jobs`（辞書・メモリだけ）。完了は 50 件まで | `backend/app/core/jobs.py` |
| 進捗 | `Job.events`（リスト・メモリだけ）。SSE は先頭から再生する | 同上 |
| 承認待ち | ワーカースレッドが `threading.Event.wait(300)` で止まって待つ。答えが無ければ「実行せず有人へ」 | `backend/app/core/intervention_bridge.py` |
| 承認を求める箇所 | Support の 0-(A)（話題の選択）と ⑥（アクション）、Review ⑦、データ管理の登録（作り直し）と削除 | `support_agent.py`・`review_agent.py`・`data_jobs.py` |
| 画面のつなぎ直し | データ管理だけ `state/activeJobs.ts`（メモリだけ）で覚える。Support・Review は覚えず、タブを離れると購読を閉じて `job_id` を失う | `frontend/src/state/activeJobs.ts`・`SupportPanel.tsx`・`ReviewPanel.tsx` |

### 4.2 スタブで確かめた、前の動き（費用 $0）

承認を求めるだけのスタブのジョブを起動し、`JobManager` を作り直して再起動の代わりにした。

```
1. 承認待ち: True / 状態: running
2. 再起動後に同じ job_id を引く: None
   再起動後に承認を送る: not_found
3. 誰も答えないまま 3 秒: completed {'action': 'cancel', 'timeout': True}
```

### 4.3 何を保存し、何を保存しないか

| 保存する | 保存しない |
|---|---|
| ジョブの種類・状態・開始と完了の時刻 | **本人確認の識別子**（`JobParams.identity`）。⑥ の本人確認は承認の前に済むので、再開に要らない |
| 引数（問い合わせ文・Review の文書・データ管理の設定） | API キー・Webhook の URL とトークン（環境変数から読み直す） |
| 進捗のイベント（画面のタイムラインと同じもの） | 実行中の AI の途中の状態（段階 B でも ⑥ の手前は保存しない） |
| 結果（画面に出す `SupportResult`・`ReviewResult` など） | |
| ⑥ の承認待ち（アクションの種類と引数・承認 ID・期限・ダイアログの値・それまでの結果） | |

> ⚠️ 問い合わせ文と Review の文書は、そのまま手元のファイルに残る。`logs/` は git の対象外で、外へは送らない。新しい順に 50 件を超えたものは消す。
> 画面側では、Review の文書がブラウザの `sessionStorage` にも残る（ブラウザのタブを閉じると消える）。

### 4.4 再起動したときの扱い

`JobManager.recover()` はアプリの起動時に 1 回だけ呼ぶ（`main.py` の lifespan）。

| 再起動の時点の状態 | 起動したあと |
|---|---|
| 完了（`completed` / `failed`） | そのまま読める |
| 実行中（承認待ちでない） | `failed` にして「再起動で中断」のイベントを足す |
| 承認待ち（段階 B の対象外） | 同上（何も実行しない） |
| ⑥ の承認待ち・期限内 | `running` のまま残し、期限の見張り（`threading.Timer`）を付け直す。承認が来れば再開する |
| ⑥ の承認待ち・期限切れ | 以前のタイムアウトと同じ扱いで閉じる（実行せず有人へ。`completed`） |

状態の値は以前と同じ 3 つ（`running` / `completed` / `failed`）だけを使う。API の型（`schemas.py`・`frontend/src/types.ts`）は変えていない。
起動時に何かを閉じたときは、ログに 1 行出る: `[jobs] 再起動の後始末: 中断 1 件・承認待ち 0 件・期限切れ 0 件`。

### 4.5 段階 B: 「止めて待つ」から「保存して終わる」へ

| | 前 | いま（Support ⑥ だけ） |
|---|---|---|
| 承認を待つあいだ | ワーカースレッドが止まって待つ | 保存してスレッドを終える。待つあいだスレッドを使わない |
| 再起動 | 承認待ちが消える | 期限内なら承認できる |
| 承認が来たら | 止まっていたスレッドが続きを走る | 新しいスレッドで ⑥ だけを実行する（AI は呼ばない） |
| 期限切れ | `wait(300)` が戻って、実行せず有人へ | 期限の見張り（`threading.Timer`）が、同じ文で閉じる。再起動のときは `recover()` が閉じる |
| 画面に届くイベント | `intervention`（waiting → resolved / timeout）→ action の完了 → result → done | 同じ（画面は変えていない） |

流れ（`jobs._support_runner` が `defer_action` を渡したときだけ。`run_support_agent_core` を直接呼ぶ MCP サーバー・テストは前のまま）:

1. ⑥ で承認が要ると、`_perform_action` は待たずに `defer(decision)` を呼ぶ。`run_support_agent_core` は、同じ設定で作った `InterventionHandler` に要求を作らせて、ダイアログの文・選択肢・期限を受け取るだけ受け取る（答えない）。
2. ⑥ 以外の残り（出典の整理・使用量の集計など）を終え、`result` イベントの代わりに `defer_action(payload)` を呼ぶ。⑥ の step の finished も出さない。
3. `_support_runner` は `DeferredAction(payload)` を返し、`JobManager._run` がそれを見て `_park()` する: 承認 ID を作り、期限を決め、メモリと保存の両方に置き、`intervention`（waiting）を出し、期限の見張りを付ける。ジョブは `running` のまま。
4. 承認・拒否（`confirm()`）・期限切れ（見張り・`recover()`）のどれかが来ると、`_take_parked()` で取り出す。取り出せた 1 回だけが `resume_support_action()` を呼び、⑥ を閉じて `result` を出し、ジョブを終える。

**二重実行しない（最多 1 回）。** 承認が来たら、まず承認待ちを**取り出して消す**（メモリは `JobManager._lock` の中で、保存は `take_checkpoint` の 1 回のトランザクションで）。取り出せた 1 回だけが実行する。
2 回目の承認・期限の見張り・`recover()` が同時に来ても、取り出せなかった側は何もしない。
実行の途中で backend が落ちた場合は、承認待ちはもう消えているので、もう一度は実行しない（次の起動でジョブは `failed`）。外へ 2 回送るより、有人で確かめるほうが安全だからである。

---

## 5. 確かめ方と費用（重点解説）

### 5.1 手順と費用

| 手順 | 内容 | 費用 |
|---|---|---|
| 1 | 仕様書を書く → PR → 許可をいただく | $0 |
| 2 | 段階 A の保存（`job_store.py`・`jobs.py`・`main.py`）とテスト | $0（スタブ） |
| 3 | 段階 A の画面（`activeJobs.ts`・`SupportPanel.tsx`・`ReviewPanel.tsx`・`api/client.ts`）とテスト | $0 |
| 4 | 段階 B（`support_agent.py`・`jobs.py`）とテスト | $0（スタブ） |
| 5 | 文書を直して PR を作る | $0 |

手順 1〜5 では AI も Embedding も呼んでいない。

#### 5.1.1 実際の画面で試した結果（2026-12-22）

「GRACE-Support」タブで、業界 saas・dry-run OFF・「ログインしようとするとエラーが出ます」を 1 回流した（AI 代 $0.0258。実行先は擬似実行）。

| 操作 | 結果 |
|---|---|
| 承認ダイアログが出たまま backend を止めて起動し直す | ログに「中断 0 件・承認待ち 1 件・期限切れ 0 件」 |
| ページを再読み込みし、「GRACE-Support」タブを開く | タイムラインと承認ダイアログが戻った |
| 「承認」を押す | `create_ticket` の擬似実行の結果が出た。再起動のあとに AI は呼んでいない |
| 再読み込みせずに承認する（AI を呼ばない偽の応答で確認・$0） | 直す前は、結果が出るまで約 40 秒「実行中…」のまま。承認の直後につなぎ直すように直したあとは、承認と同じ秒に出た（[`api/client.md`](../../../../frontend/docs/api/client.md) §3.2） |

> 📌 このときは、再読み込みすると「基本版」タブから始まり、承認ダイアログは元のタブを開くまで見えなかった。入力欄も空に戻った。
> 2026-12-23 に直し、AI を呼ばない偽の応答で、同じタブ・承認ダイアログ・質問文・業界・dry-run が戻ることを画面で確かめた（$0）。

### 5.2 終わりの基準とテスト

`tests/test_job_store.py`（18 件。2026-12-21 実行・すべて合格）。再起動は、同じ保存ファイルで `JobManager` を作り直すことで代わりにし、前の `JobManager` は `_stop()` で止める（保存先へ書かせず、期限の見張りを外す）。

| # | テスト | 確かめること |
|---|---|---|
| 1 | `test_1_finished_job_survives_restart` | 完了したジョブを作り直した `JobManager` で読むと、結果・イベント・時刻が同じ。2 回引くと同じものが返る |
| 1b | `test_1b_done_only_after_saved` | `job.done` が真になった時点で、完了が保存に書き終わっている（保存をわざと 0.3 秒遅らせて確かめる。逆順だと、その隙に読み直したジョブが「実行中」に見え、`recover()` が「中断」で閉じる。2026-12-21 に CI で起きた） |
| 2 | `test_2_running_job_becomes_interrupted` | 実行中のまま作り直すと `failed` になり、最後のイベントが「再起動で中断」 |
| 3 | `test_3_other_approvals_are_interrupted_and_not_run`（support・review・delete の 3 件） | `InterventionBridge` で待つ承認（0-(A)・Review ⑦・データ管理と同じ仕組み）のまま作り直すと `failed`。承認を送っても `not_waiting` で、続きは実行しない |
| 4 | `test_4_approve_after_restart_runs_once` | ⑥ の承認待ち → 作り直す → 承認すると、アクションが 1 回だけ実行され、`completed`・`action_result` が実行結果になる |
| 5 | `test_5_reject_does_not_run` | 拒否すると実行されない。以前と同じ文 |
| 6 | `test_6a_timeout_while_running`・`test_6b_timeout_found_at_restart` | 期限切れ（起動中・再起動後）は実行されない。以前と同じタイムアウトの文 |
| 7 | `test_7a_double_approve_runs_once`・`test_7b_approve_and_timeout_at_once` | 5 つ同時の承認・承認と期限切れの同時でも、閉じるのは 1 回だけ |
| 8 | `test_8_no_worker_thread_while_waiting` | ⑥ の承認待ちのあいだ、ワーカースレッドが残っていない |
| 9 | `test_9_identity_is_not_saved` | 保存した引数に `identity` が入っていない |
| 10 | `test_10_keeps_newest_50_finished_jobs` | 51 件目を保存すると、いちばん古い完了ジョブから消える（イベントも） |
| 11 | `test_11_broken_store_falls_back_to_memory`（壊れたファイル・開けない場所の 2 件） | 保存なしで以前どおり動き、警告ログを 1 回だけ出す |
| — | `test_without_store_still_waits_in_memory` | 保存先が無くても、⑥ の承認は同じ流れで動く |

**直す前のコードに当てた結果**: `job_store.py` は残し、`jobs.py`・`support_agent.py`・`main.py` を master の版に戻して流した。
そのままでは `INTERRUPTED_MESSAGE` が無くて読み込みで落ちたので、名前だけを補った写しでも流した。17 件中 15 件が落ち、通ったのは #10（`JobStore` だけを見る）と互換のテストの 2 件だった。
あとから足した `test_1b_done_only_after_saved` は、`Job.finish()` の順番を直す前の版に当てて落ちることを確かめた（18 件目）。

画面側は `frontend/src/state/activeJobs.test.ts` に 8 件を足した（`sessionStorage` へ書く・再読み込みで読み直す・7 つを別々に覚える・Review の文書・捨てる・壊れた値・書けないとき・上書き）。
既存のテスト（`test_jobs_generic.py`・`test_intervention_bridge.py`・`test_data_jobs.py`・`test_support_agent_core.py`・`test_api.py`・`tests/test_review_*.py`）は変えずに通った。

テストの中では、保存先を一時ファイルにする（`tests/conftest.py` の `pytest_configure` で `GRACE_JOB_DB` を設定する）。リポジトリの `logs/jobs.sqlite3` には書かない。

---

## 6. 作った範囲（重点解説）

### 6.1 作ったもの・変えたもの

| ファイル | 段階 | 内容 |
|---|---|---|
| `backend/app/core/job_store.py`（新規） | A・B | `JobStore`・`StoredJob`・`StoredCheckpoint`・`RecoverReport`・`default_store_path()`・`params_to_dict()` |
| `backend/app/core/jobs.py` | A・B | `Job` が保存も行う（`emit`・`finish`・`from_stored`）。`JobManager(store=...)`・`get()` は保存からも読む・`recover()`・`RecoverSummary`。⑥ の承認待ち（`_park` / `_take_parked` / `_resume` / 期限の見張り）。`_support_runner` が `defer_action` を渡す |
| `backend/app/main.py` | A | lifespan で起動時に `job_manager.recover()` |
| `backend/app/core/support_agent.py` | B | `DeferredAction`・`resume_support_action()`・`run_support_agent_core(defer_action=...)`・`_perform_action(defer=...)` |
| `frontend/src/state/activeJobs.ts` | A | メモリから `sessionStorage` へ。Support（基本版・業界版）と Review の種類、付帯情報（`recallJobContext`）を足した |
| `frontend/src/api/client.ts` | A | `fetchJobStatus(jobId, 'support' \| 'review')`（つなぐ前の存在確認） |
| `frontend/src/components/SupportPanel.tsx`・`ReviewPanel.tsx` | A | 起動したら覚え、表示したらつなぎ直す（データ管理と同じ形） |
| `tests/test_job_store.py`（新規）・`tests/conftest.py`・`frontend/src/state/activeJobs.test.ts` | A・B | §5.2 |

### 6.2 作らなかったもの

| 作らなかったもの | 理由 |
|---|---|
| 0-(A)・Review ⑦・データ管理の承認からの再開 | 0-(A) は回答を作る前の分かれ道で、続きに AI の途中の状態が要る。Review ⑦ とデータ管理は、利用者がその場で押すことが多い。まず ⑥ で形を確かめた |
| 実行途中からの再開（AI の途中の状態を保存して続ける） | 保存する状態が大きく、壊れやすい。中断して送り直すほうが分かりやすい |
| 複数プロセス（`--workers 2` 以上）・ジョブを止める API | 以前もできない。テーマ7の範囲外 |
| Redis への保存 | Redis は Q/A 生成の並列のときだけ必要。ジョブの保存に使うと、Redis が止まっているとアプリが動かなくなる |
| API の型の変更 | 状態は以前の 3 つのまま（§4.4） |

### 6.3 GRACE-Review への影響

- Review のジョブも段階 A で保存され、再起動しても結果が見え、画面がつなぎ直す。
- Review ⑦ の承認は以前どおり `InterventionBridge` で待つ。再起動したら中断になる（以前は消えた）。
- 共用部品の `InterventionBridge`・`support_actions.py` は変えていない。`tests/test_review_*.py` は変えずに通った。

### 6.4 許可をいただいた項目（2026-12-21・5 項目とも許可）

| # | 項目 | 内容 |
|---|---|---|
| 1 | 保存先 | SQLite のファイル `logs/jobs.sqlite3`（新しいパッケージは入れない） |
| 2 | 保存する中身 | 問い合わせ文・Review の文書・結果・進捗を手元に保存する。本人確認の識別子は保存しない。新しい順に 50 件 |
| 3 | 再起動したときの扱い | 実行中・承認待ち（⑥ 以外）は「中断」にして何も実行しない |
| 4 | 段階 B の範囲 | GRACE-Support ⑥ のアクションの承認だけ。期限は 300 秒で、承認待ちに入った時刻から数える。実行は最多 1 回 |
| 5 | 画面 | `sessionStorage` に `job_id` を置き、Support（基本版・業界版）・Review・データ管理でつなぎ直す |

---

## 7. クラス・関数一覧表

### 7.1 クラス一覧

| クラス | 場所 | 段階 | 説明 |
|---|---|---|---|
| `JobStore` | `job_store.py` | A・B | SQLite への保存・読み出し・中断・承認待ち |
| `StoredJob` | `job_store.py` | A | 保存から読み出した 1 件（引数・状態・イベント・結果・時刻） |
| `StoredCheckpoint` | `job_store.py` | B | 保存した ⑥ の承認待ち（承認 ID・期限・payload） |
| `RecoverReport` | `job_store.py` | A・B | `JobStore.recover()` の結果（中断にした `job_id`・期限内／期限切れの承認待ち） |
| `RecoverSummary` | `jobs.py` | A・B | `JobManager.recover()` の結果（中断・付け直した承認待ち・期限切れで閉じたもの） |
| `DeferredAction` | `support_agent.py` | B | ⑥ の承認を待たずに保存して終わるときの runner の戻り値 |
| `JobManager`（変更） | `jobs.py` | A・B | `store` を持つ。`recover()` を足した |

### 7.2 関数一覧（カテゴリ別）

| カテゴリ | 関数・メソッド | 段階 | 説明 |
|---|---|---|---|
| 保存 | `JobStore.save_job()` / `append_event()` / `finish()` | A | 起動・進捗・完了を書く |
| 読み出し | `JobStore.load()` / `JobManager.get()` | A | 1 件を読む |
| 再起動 | `JobStore.recover()` / `JobManager.recover()` | A・B | 実行中を中断にし、⑥ の承認待ちの期限を付け直す・期限切れを閉じる |
| 片付け | `JobStore.prune()` | A | 完了ジョブを新しい順に 50 件だけ残す |
| 承認待ち | `JobStore.save_checkpoint()` / `take_checkpoint()` | B | ⑥ の承認待ちを置く・取り出して消す |
| 再開 | `support_agent.resume_support_action()` | B | 保存したアクションを、承認・拒否・期限切れに応じて閉じる |
| 設定 | `default_store_path()` / `JobStore.from_env()` | A | `GRACE_JOB_DB` から保存先を決める |
| 画面 | `rememberJob()` / `recallJob()` / `recallJobContext()` / `forgetJob()` / `fetchJobStatus()` | A | `frontend/docs/state/activeJobs.md`・`frontend/docs/api/client.md` |

---

## 8. クラス・関数 IPO詳細

### 8.1 使用例

> 例 1・例 2 は 2026-12-21 にスタブで動かした（費用 $0）。出力はそのときのもの。例 3 は `TestClient` でアプリを起動して確かめた。

**パターンの選び方**

| やりたいこと | パターン |
|---|---|
| 再起動しても結果を読めることを確かめる | 例 1（保存 → 作り直し → 読む） |
| ⑥ の承認待ちが再起動をまたぐことを確かめる | 例 2（保存して終わる → 作り直し → 承認） |
| アプリの起動時の組み立て | 例 3（本番の入口と同じ） |

**例 1: 保存 → 作り直し → 読む（段階 A）**

```python
from backend.app.core.job_store import JobStore
from backend.app.core.jobs import JobManager

path = "/path/to/jobs.sqlite3"
m1 = JobManager(store=JobStore(path))
job = m1.start({}, runner=lambda p, emit, confirm: {"answer": "330 円です"}, kind="support")
job_id = job.job_id
# …ジョブが終わるのを待つ（job.done）…

m2 = JobManager(store=JobStore(path))   # 再起動の代わり
m2.recover()
again = m2.get(job_id)
print(again.status, again.result)
# 出力:
# completed {'answer': '330 円です'}
```

**例 2: ⑥ の承認待ちが再起動をまたぐ（段階 B）**

本物は `JobParams(query=..., vertical="saas", dry_run=False)` で ⑥ まで進めるが、AI を呼ぶので、ここでは「⑥ で承認が要るところまで進んだ」場面だけを runner で作る。

```python
from backend.app.core.support_agent import DeferredAction

def runner(params, emit, confirm):
    return DeferredAction({
        "action": {"action_type": "create_ticket", "args": {"summary": "ログインエラー"},
                   "requires_confirmation": True},
        "dry_run": True, "backend": "dry-run", "identity_checked": False,
        "intervention": {"message": "続行しますか？", "level": "confirm",
                         "reason": "アクション実行前の確認: create_ticket",
                         "options": ["はい、続行", "計画を修正", "キャンセル"],
                         "confidence_score": 0.5, "timeout_seconds": 300},
        "result": {"answer": "…", "action_result": "承認待ちです（'create_ticket'）"},
    })

m1 = JobManager(store=JobStore(path))
job = m1.start({}, runner=runner, kind="support")
# ⑥ で承認待ちになると、ワーカースレッドは終わり、保存に承認待ちが残る
iv = next(e for e in job.events if e["type"] == "intervention")["data"]["intervention_id"]
# （ここで前のプロセスが消えたとする）

m2 = JobManager(store=JobStore(path))
report = m2.recover()
print(report.rearmed == [job.job_id], m2.get(job.job_id).status)
print(m2.confirm(job.job_id, iv, True))
print(m2.confirm(job.job_id, iv, True))
again = m2.get(job.job_id)
# …again.done を待つ…
print(again.status, again.result["action_result"])
# 出力:
# True running
# resolved
# not_waiting
# completed [DRY-RUN] 'create_ticket' を実行（ログのみ・args={'summary': 'ログインエラー'}）
```

> ⚠️ 同じプロセスの中で試すときは、前の `JobManager`（`m1`）の期限の見張りを止め、保存先を外しておく（`tests/test_job_store.py` の `_stop()`）。
> そうしないと、`m1` の見張りが 300 秒後に同じ承認待ちを閉じにいく（本物の再起動では前のプロセスごと消えるので起きない）。

**例 3: 本番の入口と同じ組み立て（`main.py`）**

```python
# backend/app/main.py
@asynccontextmanager
async def lifespan(_app: FastAPI):
    summary = job_manager.recover()      # 起動時に 1 回
    if summary.interrupted or summary.rearmed or summary.expired:
        logger.info(
            f"[jobs] 再起動の後始末: 中断 {len(summary.interrupted)} 件・"
            f"承認待ち {len(summary.rearmed)} 件・期限切れ {len(summary.expired)} 件"
        )
    yield

app = FastAPI(lifespan=lifespan, ...)
```

実行中のまま残ったジョブを 1 件保存しておき、`TestClient(app)` で起動したときの出力:

```
INFO backend.app.main: [jobs] 再起動の後始末: 中断 1 件・承認待ち 0 件・期限切れ 0 件
failed            ← GET /api/review/result/{job_id} の status
```

### 8.2 JobStore クラス

#### 概要

ジョブを SQLite の 1 ファイルに保存する。書き込みは 1 つの接続とロックで順番に行う（ジョブはスレッドごとに走るため）。
保存に失敗しても例外を外へ出さず、警告ログを 1 回出して、以後は何もしない（メモリだけで以前どおり動く。§5.2 #11）。

#### シグネチャ

```python
class JobStore:
    def __init__(self, path: str) -> None: ...
    @classmethod
    def from_env(cls) -> Optional["JobStore"]: ...
    @property
    def enabled(self) -> bool: ...
```

#### パラメータ

| 名前 | 型 | 既定 | 説明 |
|---|---|---|---|
| `path` | `str` | — | 保存ファイル。`":memory:"` も可（テスト用）。親ディレクトリが無ければ作る |

#### IPO

| Input | Process | Output |
|---|---|---|
| `path` | 1. 親ディレクトリを作る<br>2. ファイルを開く（無ければ作る）<br>3. WAL を有効にする<br>4. 表 `jobs`・`events`・`checkpoints` が無ければ作る | 使える `JobStore`。開けなければ `enabled == False`（すべてのメソッドが何もしない・`load` は None） |

表の形:

| 表 | 列 |
|---|---|
| `jobs` | `job_id`（主キー）・`kind`・`params`（JSON・identity を除く）・`status`・`result`（JSON）・`created_at`・`finished_at` |
| `events` | `job_id`・`seq`・`record`（JSON）。主キーは (`job_id`, `seq`) |
| `checkpoints` | `job_id`（主キー）・`intervention_id`・`deadline`・`payload`（JSON: `DeferredAction.payload`） |

#### 使用例

例 1・例 2（§8.1）。

### 8.3 JobStore のメソッド

| メソッド | Input | Process | Output |
|---|---|---|---|
| `save_job(job_id, kind, params, created_at)` | ジョブの基本情報 | `params_to_dict()` で `identity` を外して JSON にし、`jobs` に入れる（`status='running'`） | なし |
| `append_event(job_id, record)` | `Job.emit()` が作った 1 件 | `events` に入れる | なし |
| `finish(job_id, status, result, finished_at, keep=50)` | 完了の情報 | `jobs` を更新し、`prune(keep)` を呼ぶ | なし |
| `load(job_id)` | `job_id` | `jobs`・`events` を読む | `StoredJob` か `None` |
| `prune(keep=50)` | 残す数 | 完了ジョブを `finished_at` の新しい順に `keep` 件残し、ほかを消す（イベント・承認待ちも） | 消した件数 |
| `save_checkpoint(job_id, intervention_id, deadline, payload)` | ⑥ の承認待ち | `checkpoints` に入れる（同じジョブの前のものは置き換える） | なし |
| `take_checkpoint(job_id, intervention_id)` | 承認 ID | 1 回のトランザクションで「読んで消す」 | 取り出せたら `payload`、もう無ければ `None` |
| `recover(error_event, now=None)` | 中断のイベント（`SupportEvent` の dict）・現在時刻 | 承認待ちを期限で分ける。承認待ちの無い `running` のジョブを `failed` にして `error_event` を最後のイベントとして足す | `RecoverReport` |

使用例は例 1・例 2（§8.1）。

### 8.4 JobManager の変更

| メソッド | 変更 |
|---|---|
| `__init__(store=None)` | `store` を受け取る。`None` ならメモリだけ（既存のテストはこのまま動く） |
| `start()` | `store.save_job()` を呼ぶ。`Job` に `store` を渡し、`emit()`・`finish()` が保存も行う |
| `get(job_id)` | メモリに無ければ `store.load()` から `Job.from_stored()` で組み立て、メモリに置く（以後は同じものを返す。runner は無い） |
| `confirm(job_id, intervention_id, approve, selected_option)` | `InterventionBridge` で待つ承認を先に探す。無ければ ⑥ の承認待ちを `_take_parked()` で取り出し、取れたら新しいスレッドで `resume_support_action()` を走らせて `"resolved"`。取れなければ `"not_waiting"` |
| `recover()`（新規） | `store.recover()` を呼ぶ。期限内の ⑥ の承認待ちはメモリへ戻して見張りを付け直し、期限切れはタイムアウトとして閉じる。`RecoverSummary` を返す |
| `_run()` | runner が `DeferredAction` を返したら `_park()` してスレッドを終える（ジョブは `running` のまま） |

使用例は例 2・例 3（§8.1）。

### 8.5 support_agent の変更

#### `run_support_agent_core(..., defer_action=None)`

| Input | Process | Output |
|---|---|---|
| 以前の引数 ＋ `defer_action: Optional[Callable[[Dict], None]]` | `defer_action` が渡され、⑥ で承認が要るとき: 本人確認を済ませたあと、承認を待たずに、同じ設定の `InterventionHandler` でダイアログの値を作る。`action_result` を「承認待ちです（'…'）」にして残りの組み立てを終え、最後に `result` イベントの代わりに `defer_action(payload)` を呼ぶ。⑥ の step の finished も出さない | `SupportResult`（⑥ は未完了） |

`defer_action` を渡さなければ以前どおり（MCP サーバー・既存テストの呼び方は変わらない）。渡すのはジョブの runner（`jobs._support_runner`）だけである。

#### `DeferredAction(payload)`

| キー | 中身 |
|---|---|
| `action` | `ActionRequest` の dict（`action_type` / `args` / `requires_confirmation`） |
| `dry_run` | 実行先を作り直すときの値 |
| `backend` / `identity_checked` | ⑥ の step イベントに載せる値 |
| `intervention` | 承認ダイアログの値（`message` / `level` / `reason` / `options` / `confidence_score` / `timeout_seconds`） |
| `result` | ⑥ 以外を終えた `SupportResult` の dict |

#### `resume_support_action(payload, decision, emit=None, intervention_id="")`

| Input | Process | Output |
|---|---|---|
| `payload`・`decision`（`"approve"` / `"reject"` / `"timeout"`）・`emit`・承認 ID | 承認なら `intervention`（resolved・proceed）を出し、`create_action_backend(dry_run=payload の値)` で実行先を作り直して実行する。拒否なら resolved・cancel、期限切れなら timeout を出し、実行しない。続けて `log`・⑥ の step finished・`result` を出す | 結果の dict（`action_result` を書き換えたもの）。`decision` が 3 つ以外なら `ValueError` |

使用例は例 2（§8.1）。

---

## 9. 設定・定数

| 名前 | 値 | 場所 | 説明 |
|---|---|---|---|
| `GRACE_JOB_DB`（環境変数） | 未設定なら `logs/jobs.sqlite3`（`DEFAULT_DB_PATH`。リポジトリ直下からの絶対パス） | `job_store.py` | 保存ファイル。空文字なら保存しない（メモリだけ） |
| `MAX_FINISHED_JOBS` | 50 | `jobs.py` | メモリと保存の両方で、残す完了ジョブの数 |
| `intervention.default_timeout` | 300 秒 | `config/grace_config.yml` | ⑥ の承認の期限。承認待ちに入った時刻から数える |
| `INTERRUPTED_MESSAGE` | 「❌ サーバーが再起動したため、この実行は中断しました。もう一度実行してください。」 | `jobs.py` | 中断のイベントの文（`type="error"`） |
| `PENDING_ACTION_MESSAGE` | 「承認待ちです（'{action_type}'）」 | `support_agent.py` | 承認待ちのあいだの `action_result`（再開すると実際の結果で上書きする） |

---

## 10. エクスポート

```python
# backend/app/core/job_store.py
__all__ = [
    "DEFAULT_DB_PATH",
    "JobStore",
    "RecoverReport",
    "StoredCheckpoint",
    "StoredJob",
    "default_store_path",
    "params_to_dict",
]
```

---

## 11. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-12-21 | 初版（仕様書・許可待ち。直下 `docs/job_persistence_spec.md`）。段階 A（保存・中断・つなぎ直し）と段階 B（Support ⑥ の承認からの再開） |
| 1.1 | 2026-12-21 | 5 項目の許可をいただいて実装し、`backend/app/core/docs/job_store.md` へ移した。予定の記述を実装に合わせた（`StoredCheckpoint`・`RecoverSummary`・`DeferredAction`・`fetchJobStatus`・`recallJobContext` を追記、Review の文書も `sessionStorage` に置くこと、承認ダイアログが出る時点が回答の組み立てのあとになること）。使用例を動かした出力に置き換え、§5.2 にテスト 17 件と直す前のコードでの結果を書いた |
| 1.2 | 2026-12-21 | `Job.finish()` を「保存してからメモリを書き換える」順に直し（CI で、完了したジョブを読み直すと保存がまだ実行中に見えて「中断」になった）、それを必ず起こすテスト `test_1b_done_only_after_saved` を足した（18 件） |
| 1.3 | 2026-12-22 | 実際の画面で §3.3 を試した結果を §5.1.1 に書いた（承認待ちのまま再起動 → 承認で結果が出る。AI 代 $0.0258）。そのとき見つかった、再読み込みせずに承認すると画面だけ約 40 秒「実行中…」のままになる件は、承認の直後につなぎ直すように直した |
| 1.4 | 2026-12-23 | 再読み込みのあとに、開いていたタブと入力欄も戻るようになったことを §3.2・§5.1.1 に書いた（画面側の変更） |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    MAIN["main.py"] --> JM["jobs.py"]
    API["api/*.py"] --> JM
    JM --> JS["job_store.py"]
    JM --> IB["intervention_bridge.py"]
    JM --> SA["support_agent.py"]
    SA --> ACT["support_actions.py"]
    JS --> SQL["sqlite3"]
    UI["SupportPanel / ReviewPanel / DataJobPanel"] --> AJ["state/activeJobs.ts"]
    UI --> CL["api/client.ts"]
    AJ --> SS["sessionStorage"]
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class MAIN,JM,API,JS,IB,SA,ACT,SQL,UI,AJ,CL,SS default
```
