# job_store.py - ジョブと承認待ちの保存・再開 ドキュメント

**Version 1.0** | 最終更新: 2026-12-21

> **状態: 仕様書（許可待ち・未実装）。** `backend/app/core/job_store.py` はまだ無い。本書は、作る前に内容を確かめるための仕様である。
> **許可をいただきたい項目は §6.4 にある。** 実装したら `backend/app/core/docs/job_store.md` へ移し、実際に動かして確かめた内容へ直す。

> **確かめたことと、まだ確かめていないこと**
>
> | 項目 | 状態 | 該当箇所 |
> |---|---|---|
> | 今のジョブと承認待ちの持ち方（メモリだけ・承認はスレッドを止めて待つ） | コードを読んで確かめた | §4.1 |
> | 再起動するとジョブも承認待ちも消え、あとから承認を送っても `not_found` になる | スタブで確かめた（費用 $0） | §4.2 |
> | GRACE-Support・GRACE-Review のタブを切り替えると、実行中のジョブを追えなくなる | **コードを読んだだけ**（`SupportPanel.tsx`・`ReviewPanel.tsx` の後片付け）。画面では見ていない | §4.1 |
> | 本書の使用例の出力 | **未実行**（予定の出力。作っていないため） | §8.1 |

---

## 目次

- [概要](#概要)
- [1. アーキテクチャ構成図](#1-アーキテクチャ構成図)
- [2. モジュール構成図](#2-モジュール構成図)
- [3. 使い方（利用者から見て変わること）](#3-使い方利用者から見て変わること)
- [4. 今の持ち方と、変えたあとの持ち方（重点解説）](#4-今の持ち方と変えたあとの持ち方重点解説)
- [5. 確かめ方と費用（重点解説）](#5-確かめ方と費用重点解説)
- [6. 作る範囲と許可事項（重点解説）](#6-作る範囲と許可事項重点解説)
- [7. クラス・関数一覧表](#7-クラス関数一覧表)
- [8. クラス・関数 IPO詳細](#8-クラス関数-ipo詳細)
- [9. 設定・定数](#9-設定定数)
- [10. エクスポート](#10-エクスポート)
- [11. 変更履歴](#11-変更履歴)
- [付録: 依存関係図](#付録-依存関係図)

---

## 概要

ジョブ（GRACE-Support・GRACE-Review・データ管理の 1 回の実行）は、今はメモリにしか無い。サーバーが再起動すると、実行中のものも完了したものも消える。
`./run_dev.sh` は `uvicorn --reload` で起動するので、`.py` を保存するたびに再起動する。承認待ちも同じで、スレッドを止めて最大 5 分待ち、再起動すると消える。

本書は、これを 2 段階で直す。

- **段階 A（保存）**: ジョブの記録・進捗・結果を SQLite に保存する。再起動しても結果を読める。実行中だったジョブは「再起動で中断」と記録し、何も実行しない。画面は、タブの切り替えやページの再読み込みのあとにつなぎ直す。
- **段階 B（承認からの再開）**: GRACE-Support ⑥ のアクションの承認だけ、スレッドを止めて待つのをやめる。実行するアクションを保存してスレッドを終え、承認が来たら ⑥ だけを続きから実行する（AI は呼び直さない）。期限内なら、再起動をまたいでも承認できる。

長く走るエージェントの「中断 → 保存 → 再開」（durable execution）の考え方である。LangGraph の checkpointer と interrupt、Anthropic の Managed Agents がセッションを保存するのと同じ形を、GRACE の小さな範囲で作る。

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
| 1 | 保存 | `job_store.JobStore`（新規） | 標準ライブラリの `sqlite3`。ファイルは `logs/jobs.sqlite3`（git の対象外） |
| 2 | 読み出し | `JobStore.load()` ＋ `JobManager.get()` | メモリに無ければ保存から組み立てる |
| 3 | 中断として閉じる | `JobStore.recover()` ＋ `JobManager.recover()` | アプリの起動時に 1 回呼ぶ |
| 4 | 承認待ちの保存 | `support_agent._perform_action()`（`defer_action` を足す）＋ `JobStore.save_checkpoint()` | 本人確認は保存の前に済ませる |
| 5 | 1 回だけ実行 | `JobStore.take_checkpoint()` ＋ `support_agent.resume_support_action()`（新規） | 取り出しと削除を 1 回の書き込みで行うので、2 回承認しても 2 回は実行しない |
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
        JM["jobs.JobManager<br>メモリ上のジョブ"]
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
    J->>S: run_support_agent_core（defer_action つき）
    S->>D: ⑥ のアクションを保存（期限つき）
    S-->>U: intervention（waiting）
    Note over S: スレッドはここで終わる
    Note over J,D: サーバーが再起動する
    J->>D: recover()（期限内なので承認待ちのまま）
    U->>J: GET /api/support/stream（つなぎ直し）
    J-->>U: 保存したイベントを先頭から（承認ダイアログが出る）
    U->>J: POST /api/support/confirm（承認）
    J->>D: take_checkpoint（取り出して消す）
    J->>S: resume_support_action
    S-->>U: intervention（resolved）→ action 完了 → done
```

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph Store["job_store.py（新規）"]
        JSC["JobStore"]
        SJ["StoredJob"]
        RR["RecoverReport"]
    end
    subgraph Jobs["jobs.py（変更）"]
        JMC["JobManager<br>store を持つ"]
        JOB["Job<br>emit / finish が保存も行う"]
    end
    subgraph Support["support_agent.py（変更）"]
        PA["_perform_action<br>defer_action"]
        RSA["resume_support_action（新規）"]
    end
    JMC --> JSC
    JOB --> JSC
    JSC --> SJ
    JSC --> RR
    JMC --> RSA
    PA --> JMC
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class JSC,SJ,RR,JMC,JOB,PA,RSA default
style Store fill:#1a1a1a,stroke:#fff,color:#fff
style Jobs fill:#1a1a1a,stroke:#fff,color:#fff
style Support fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| パッケージ | 用途 | 追加か |
|---|---|---|
| `sqlite3`（標準ライブラリ） | 保存 | 追加なし（新しいパッケージは入れない） |
| `json`（標準ライブラリ） | 引数・結果・イベントを文字列にする | 追加なし |

### 2.3 内部依存モジュール

| モジュール | 使い方 |
|---|---|
| `backend/app/core/jobs.py` | `JobManager` が `JobStore` を持ち、書き込みと読み出しを任せる |
| `backend/app/core/intervention_bridge.py` | 変えない。段階 B の対象外の承認（0-(A)・Review ⑦・データ管理）は今どおりここで待つ |
| `backend/app/core/support_agent.py` | ⑥ の承認待ちを保存する入口と、再開の関数を足す |
| `support_actions.py` | 再開のとき `create_action_backend(dry_run=False)` で実行先を作り直す。変えない |
| `backend/app/main.py` | 起動時に `job_manager.recover()` を呼ぶ |

---

## 3. 使い方（利用者から見て変わること）

### 3.1 再起動しても、終わった結果が見える（段階 A）

今は、`.py` を保存して backend が再起動すると、画面の結果は残っていても、`GET /api/support/result/{job_id}` は 404 になる。
変えたあとは、再起動のあとも同じ `job_id` で結果と進捗を返す。保存するのは新しい順に 50 件（今メモリに置いている数 `MAX_FINISHED_JOBS` と同じ）。

### 3.2 タブを切り替えても、ページを再読み込みしても、続きが見える（段階 A）

1. 「GRACE-Support」タブで問い合わせを送る。
2. 実行中に「データ管理」タブへ移る（またはページを再読み込みする）。
3. 「GRACE-Support」タブへ戻る。

今は、手順 3 で画面が空に戻り、裏で走っているジョブは見えない。承認待ちに来ても誰にも見えないまま、5 分で「実行せず有人へ」になる。
変えたあとは、手順 3 で進捗のタイムラインが先頭から出直し、承認待ちなら承認ダイアログが出る。終わっていれば結果が出る。

- 覚えておく場所は、ブラウザの `sessionStorage`（ブラウザのタブごと。タブを閉じると消える）。基本版・業界版・Review・データ管理の 4 つを別々に覚える。
- 入力欄の文字は戻らない（今のとおり、タブ切替だけで戻る）。戻るのは、進捗・承認ダイアログ・結果だけである。
- ジョブが見つからない（50 件を超えて消えた・保存ファイルを消した）ときは、覚えていた `job_id` を捨てて、空の画面から始める。

### 3.3 GRACE-Support ⑥ の承認を待っているあいだに再起動したとき（段階 B）

⑥ の承認を求めるのは、副作用のある実行先のときだけである。画面の「dry-run」は**既定で OFF** なので、Webhook の URL を設定していなければ
「擬似実行」（外へは何も送らない）になり、承認ダイアログが出る（「dry-run」を ON にすると承認を求めないので、変化は見えない）。

1. 「GRACE-Support」タブで、業界 saas・dry-run OFF のまま「ログインしようとするとエラーが出ます」のような問い合わせを送る
   （saas は「エラー」「不具合」「バグ」で `create_ticket` になる。ec は本人確認の台帳 `SUPPORT_IDENTITY_FILE` が無いとアクションまで進まないので、試すには向かない）。
2. 承認ダイアログが出たら、何も押さずに backend を再起動する（`.py` を保存するなど）。
3. 画面がつなぎ直すと、承認ダイアログがもう一度出る。
4. 「承認」を押すと、⑥ だけが実行されて結果が出る。AI は呼び直さないので、費用は増えない。

| 押したもの | 結果（今と同じ文） |
|---|---|
| 承認 | アクションを実行した結果（擬似実行なら「'create_ticket' を擬似実行しました…」） |
| 拒否 | 「アクション 'create_ticket' はキャンセルされました」 |
| 期限（5 分）まで押さない | 「承認待ちがタイムアウトしたため 'create_ticket' は実行せず、有人対応へエスカレーションします」 |
| 2 回押す（2 つの画面から） | 1 回目だけが効く。2 回目は `not_waiting`（実行しない） |

期限は今と同じ `intervention.default_timeout`（300 秒）で、**承認待ちに入った時刻から**数える。再起動しても延びない。

### 3.4 そのほかの承認待ち・実行中に再起動したとき（段階 A）

次の承認待ちは段階 B の対象外で、再起動したら「中断」になる。何も実行しない。

| 承認待ち | 再起動したとき |
|---|---|
| GRACE-Support 0-(A) の話題の選択 | 中断（`failed`）。もう一度送り直す |
| GRACE-Review ⑦ のアクション | 中断（`failed`）。実行しない |
| データ管理の登録（作り直し）・削除の確認 | 中断（`failed`）。登録も削除もしない |

承認待ちでなく、実行の途中だったジョブも中断になる。タイムラインの最後に「❌ サーバーが再起動したため、この実行は中断しました。もう一度実行してください。」が出る。

> ⚠️ データ管理の登録・チャンク化が**途中まで進んでいた**場合、途中までの出力（ファイル・Qdrant の点）は残る。今の「実行中に止まった」と同じで、元へ戻す処理はしない。
> Q/A 生成を Celery で流していた場合、ワーカー側のタスクは動き続ける（今と同じ）。

### 3.5 保存したものを消したいとき

保存ファイルは `logs/jobs.sqlite3` の 1 つだけである。backend を止めてから、このファイルを消せばよい（消すと、過去の結果はすべて見えなくなる）。

---

## 4. 今の持ち方と、変えたあとの持ち方（重点解説）

### 4.1 今の持ち方（コードを読んで確かめた）

| 対象 | 今 | 場所 |
|---|---|---|
| ジョブ | `JobManager._jobs`（辞書・メモリだけ）。完了は 50 件まで | `backend/app/core/jobs.py` |
| 進捗 | `Job.events`（リスト・メモリだけ）。SSE は先頭から再生する | 同上 |
| 承認待ち | ワーカースレッドが `threading.Event.wait(300)` で止まって待つ。答えが無ければ「実行せず有人へ」 | `backend/app/core/intervention_bridge.py` |
| 承認を求める箇所 | Support の 0-(A)（話題の選択）と ⑥（アクション）、Review ⑦、データ管理の登録（作り直し）と削除 | `support_agent.py`・`review_agent.py`・`data_jobs.py` |
| 画面のつなぎ直し | データ管理だけ `state/activeJobs.ts`（メモリだけ）で覚える。Support・Review は覚えず、タブを離れると購読を閉じて `job_id` を失う | `frontend/src/state/activeJobs.ts`・`SupportPanel.tsx`・`ReviewPanel.tsx` |

文書にも制約として書かれている（`backend/app/core/docs/core_process_flow.md` §3.3「メモリ上に保持・永続化なし｜再起動で全ジョブが消え、`job_id` は 404」）。

### 4.2 スタブで確かめた結果（費用 $0）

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
| ⑥ の承認待ち（アクションの種類と引数・承認 ID・期限・それまでの結果） | |

> ⚠️ 問い合わせ文と Review の文書は、そのまま手元のファイルに残る。`logs/` は git の対象外で、外へは送らない。新しい順に 50 件を超えたものは消す。

### 4.4 再起動したときの扱い

`recover()` はアプリの起動時に 1 回だけ呼ぶ。

| 再起動の時点の状態 | 起動したあと |
|---|---|
| 完了（`completed` / `failed`） | そのまま読める |
| 実行中（承認待ちでない） | `failed` にして「再起動で中断」のイベントを足す |
| 承認待ち（段階 B の対象外） | 同上（何も実行しない） |
| ⑥ の承認待ち・期限内 | `running` のまま残し、期限の見張りを付け直す。承認が来れば再開する |
| ⑥ の承認待ち・期限切れ | 今のタイムアウトと同じ扱いで閉じる（実行せず有人へ。`completed`） |

状態の値は今と同じ 3 つ（`running` / `completed` / `failed`）だけを使う。API の型（`schemas.py`・`frontend/src/types.ts`）は変えない。

### 4.5 段階 B: 「止めて待つ」から「保存して終わる」へ

| | 今 | 変えたあと（Support ⑥ だけ） |
|---|---|---|
| 承認を待つあいだ | ワーカースレッドが止まって待つ | 保存してスレッドを終える。待つあいだスレッドを使わない |
| 再起動 | 承認待ちが消える | 期限内なら承認できる |
| 承認が来たら | 止まっていたスレッドが続きを走る | 新しいスレッドで ⑥ だけを実行する（AI は呼ばない） |
| 期限切れ | `wait(300)` が戻って、実行せず有人へ | 期限の見張り（`threading.Timer`）が、同じ文で閉じる。再起動のときは `recover()` が閉じる |
| 画面に届くイベント | `intervention`（waiting → resolved / timeout）→ action の完了 → done | 同じ（画面は変えなくてよい） |

**二重実行しない（最多 1 回）。** 承認が来たら、まず保存から承認待ちを**取り出して消す**（1 回の書き込み）。取り出せた 1 回だけが実行する。
2 回目の承認・期限の見張り・`recover()` が同時に来ても、取り出せなかった側は何もしない。
実行の途中で backend が落ちた場合は、実行されたか分からないので、もう一度は実行しない（ジョブは `failed`）。外へ 2 回送るより、有人で確かめるほうが安全だからである。

---

## 5. 確かめ方と費用（重点解説）

### 5.1 手順と費用

| 手順 | 内容 | 費用 |
|---|---|---|
| 1 | 本書を書く → PR → 許可をいただく | $0 |
| 2 | 段階 A の保存（`job_store.py`・`jobs.py`・`main.py`）とテスト | $0（スタブ） |
| 3 | 段階 A の画面（`activeJobs.ts`・`SupportPanel.tsx`・`ReviewPanel.tsx`）とテスト | $0 |
| 4 | 段階 B（`support_agent.py`・`jobs.py`）とテスト | $0（スタブ） |
| 5 | 文書を直して PR を作る | $0 |

AI も Embedding も呼ばない。実際の画面で §3.3 を試すと、AI 代がふつうの問い合わせ 1 回分（評価で測った 1 問あたり $0.014〜$0.023）かかるので、試すかどうかは手順 5 のあとで伺う。

### 5.2 終わりの基準（先に決めておく）

次のテストがすべて通り、**直す前のコードに当てると落ちる**こと（CLAUDE.md の作業原則）。

| # | テスト（`tests/test_job_store.py`・新規） | 確かめること |
|---|---|---|
| 1 | 完了したジョブを保存 → 作り直した `JobManager` で読む | 結果・イベント・時刻が同じ |
| 2 | 実行中のまま作り直す | `failed` になり、最後のイベントが「再起動で中断」 |
| 3 | 0-(A)・Review ⑦・データ管理の承認待ちのまま作り直す | `failed`。runner の続き（アクション・削除）は呼ばれない |
| 4 | ⑥ の承認待ち → 作り直す → 承認 | アクションが 1 回だけ実行され、`completed`・結果の `action_result` が実行結果になる |
| 5 | ⑥ の承認待ち → 拒否 | 実行されない。今と同じ文 |
| 6 | ⑥ の承認待ち → 期限切れ（起動中・再起動後の両方） | 実行されない。今と同じタイムアウトの文 |
| 7 | 同じ承認を 2 回・承認と期限切れが同時 | 実行は 1 回だけ。2 回目は `not_waiting` |
| 8 | ⑥ の承認待ちのあいだ | ワーカースレッドが残っていない |
| 9 | 保存した引数 | `identity` が入っていない |
| 10 | 51 件目を保存 | 古い完了ジョブから消える（50 件） |
| 11 | 保存ファイルが壊れている・書けない | 保存なしで今どおり動き、警告ログを 1 回出す（アプリは止めない） |

画面側は `frontend/src/state/activeJobs.test.ts` に足す（`sessionStorage` へ書く・読む・捨てる・4 つを別々に覚える）。
既存のテスト（`test_jobs_generic.py`・`test_intervention_bridge.py`・`test_data_jobs.py`・`test_support_agent_core.py`・`tests/test_review_*.py`）は変えずに通ること。

テストの中では保存先を一時ファイルにする（`tests/conftest.py` で `GRACE_JOB_DB` を設定する）。リポジトリの `logs/jobs.sqlite3` には書かない。

---

## 6. 作る範囲と許可事項（重点解説）

### 6.1 作るもの・変えるもの

| ファイル | 段階 | 内容 |
|---|---|---|
| `backend/app/core/job_store.py`（新規） | A・B | `JobStore`・`StoredJob`・`RecoverReport` |
| `backend/app/core/jobs.py` | A・B | `JobManager` が `JobStore` を持つ。`get()` は保存からも読む。`recover()` を足す。`confirm()` は保存した承認待ちも探す |
| `backend/app/main.py` | A | 起動時に `job_manager.recover()` |
| `backend/app/core/support_agent.py` | B | `run_support_agent_core(defer_action=...)`・`_perform_action` の保存の分かれ道・`resume_support_action()`（新規） |
| `frontend/src/state/activeJobs.ts` | A | メモリから `sessionStorage` へ。Support（基本版・業界版）と Review の種類を足す |
| `frontend/src/components/SupportPanel.tsx`・`ReviewPanel.tsx` | A | 起動したら覚え、表示したらつなぎ直す（データ管理と同じ形） |
| `tests/test_job_store.py`（新規）・`tests/conftest.py`・`frontend/src/state/activeJobs.test.ts` | A・B | §5.2 |
| 文書 | A・B | 本書を `backend/app/core/docs/job_store.md` へ移す。`jobs.md`・`support_agent.md`・`core_process_flow.md` §3.3・`frontend/docs/state/activeJobs.md`・`SupportPanel.md`・`ReviewPanel.md`・索引 |

### 6.2 作らないもの

| 作らないもの | 理由 |
|---|---|
| 0-(A)・Review ⑦・データ管理の承認からの再開 | 0-(A) は回答を作る前の分かれ道で、続きに AI の途中の状態が要る。Review ⑦ とデータ管理は、利用者がその場で押すことが多い。まず ⑥ で形を確かめる |
| 実行途中からの再開（AI の途中の状態を保存して続ける） | 保存する状態が大きく、壊れやすい。中断して送り直すほうが分かりやすい |
| 複数プロセス（`--workers 2` 以上）・ジョブを止める API | 今もできない。テーマ7の範囲外 |
| Redis への保存 | 今は Q/A 生成の並列のときだけ必要。ジョブの保存に使うと、Redis が止まっているとアプリが動かなくなる |
| API の型の変更 | 状態は今の 3 つのまま（§4.4） |

### 6.3 GRACE-Review への影響

- Review のジョブも段階 A で保存され、再起動しても結果が見え、画面がつなぎ直す。
- Review ⑦ の承認は今どおり `InterventionBridge` で待つ。再起動したら中断になる（今は消える）。
- 共用部品の `InterventionBridge`・`support_actions.py` は変えない。`tests/test_review_*.py` を流して確かめる。

### 6.4 許可をいただきたいこと

| # | 項目 | 内容 |
|---|---|---|
| 1 | 保存先 | SQLite のファイル `logs/jobs.sqlite3`（新しいパッケージは入れない） |
| 2 | 保存する中身 | 問い合わせ文・Review の文書・結果・進捗を手元に保存する。本人確認の識別子は保存しない。新しい順に 50 件 |
| 3 | 再起動したときの扱い | 実行中・承認待ち（⑥ 以外）は「中断」にして何も実行しない |
| 4 | 段階 B の範囲 | GRACE-Support ⑥ のアクションの承認だけ。期限は今と同じ 300 秒で、承認待ちに入った時刻から数える。実行は最多 1 回 |
| 5 | 画面 | `sessionStorage` に `job_id` を置き、Support（基本版・業界版）・Review・データ管理でつなぎ直す |

---

## 7. クラス・関数一覧表

### 7.1 クラス一覧

| クラス | 段階 | 説明 |
|---|---|---|
| `JobStore`（新規） | A・B | SQLite への保存・読み出し・中断・承認待ち |
| `StoredJob`（新規） | A | 保存から読み出した 1 件（引数・状態・イベント・結果・時刻） |
| `RecoverReport`（新規） | A・B | `recover()` の結果（中断にした件数・付け直した承認待ち・期限切れで閉じたもの） |
| `JobManager`（変更） | A・B | `store` を持つ。`recover()` を足す |

### 7.2 関数一覧（カテゴリ別）

| カテゴリ | 関数・メソッド | 段階 | 説明 |
|---|---|---|---|
| 保存 | `JobStore.save_job()` / `append_event()` / `finish()` | A | 起動・進捗・完了を書く |
| 読み出し | `JobStore.load()` | A | 1 件を読む |
| 再起動 | `JobStore.recover()` / `JobManager.recover()` | A・B | 実行中を中断にし、⑥ の承認待ちの期限を付け直す |
| 片付け | `JobStore.prune()` | A | 完了ジョブを新しい順に 50 件だけ残す |
| 承認待ち | `JobStore.save_checkpoint()` / `take_checkpoint()` | B | ⑥ の承認待ちを置く・取り出して消す |
| 再開 | `support_agent.resume_support_action()` | B | 保存したアクションを、承認・拒否・期限切れに応じて閉じる |

---

## 8. クラス・関数 IPO詳細

### 8.1 使用例

> ⚠️ 以下の出力は**予定の出力**である。まだ作っていないので、実行していない。実装したら動かして、実際の出力に直す。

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

store = JobStore("/tmp/jobs.sqlite3")
m1 = JobManager(store=store)
job = m1.start({}, runner=lambda p, emit, confirm: {"answer": "330 円です"}, kind="support")
job_id = job.job_id
# …ジョブが終わるのを待つ…

m2 = JobManager(store=JobStore("/tmp/jobs.sqlite3"))   # 再起動の代わり
m2.recover()
again = m2.get(job_id)
print(again.status, again.result)
# 出力（予定）:
# completed {'answer': '330 円です'}
```

**例 2: ⑥ の承認待ちが再起動をまたぐ（段階 B）**

```python
m1 = JobManager(store=JobStore(path))
job = m1.start(JobParams(query="ログインしようとするとエラーが出ます", vertical="saas", dry_run=False))
# ⑥ で承認待ちになると、ワーカースレッドは終わり、保存に承認待ちが残る
iv = next(e for e in job.events if e["type"] == "intervention")["data"]["intervention_id"]

m2 = JobManager(store=JobStore(path))
report = m2.recover()
print(report.rearmed)                         # 出力（予定）: ['<job_id>']
print(m2.confirm(job.job_id, iv, True))       # 出力（予定）: resolved
print(m2.confirm(job.job_id, iv, True))       # 出力（予定）: not_waiting（2 回目は実行しない）
```

**例 3: 本番の入口と同じ組み立て（`main.py`）**

```python
# backend/app/main.py（予定）
from contextlib import asynccontextmanager
from backend.app.core.jobs import job_manager

@asynccontextmanager
async def lifespan(app):
    report = job_manager.recover()      # 起動時に 1 回
    logger.info(f"[jobs] 中断 {report.interrupted} 件・承認待ち {len(report.rearmed)} 件・期限切れ {report.expired} 件")
    yield
```

### 8.2 JobStore クラス

#### 概要

ジョブを SQLite の 1 ファイルに保存する。書き込みは 1 つの接続とロックで順番に行う（ジョブはスレッドごとに走るため）。
保存に失敗しても例外を外へ出さず、警告ログを 1 回出して、メモリだけで今どおり動く（§5.2 #11）。

#### シグネチャ

```python
class JobStore:
    def __init__(self, path: str) -> None: ...
```

#### パラメータ

| 名前 | 型 | 既定 | 説明 |
|---|---|---|---|
| `path` | `str` | — | 保存ファイル。`":memory:"` も可（テスト用） |

#### IPO

| Input | Process | Output |
|---|---|---|
| `path` | 1. ファイルを開く（無ければ作る）<br>2. WAL を有効にする<br>3. 表 `jobs`・`events`・`checkpoints` が無ければ作る | 使える `JobStore`。開けなければ「保存なし」の状態（すべてのメソッドが何もしない） |

表の形（予定）:

| 表 | 列 |
|---|---|
| `jobs` | `job_id`（主キー）・`kind`・`params`（JSON・identity を除く）・`status`・`result`（JSON）・`created_at`・`finished_at` |
| `events` | `job_id`・`seq`・`record`（JSON）。主キーは (`job_id`, `seq`) |
| `checkpoints` | `job_id`（主キー）・`intervention_id`・`deadline`・`payload`（JSON: アクション・ドライランの値・それまでの結果） |

#### 使用例

例 1（§8.1）。

### 8.3 JobStore のメソッド

| メソッド | Input | Process | Output |
|---|---|---|---|
| `save_job(job_id, kind, params, created_at)` | ジョブの基本情報 | `params` から `identity` を外して JSON にし、`jobs` に入れる | なし |
| `append_event(job_id, record)` | `Job.emit()` が作った 1 件 | `events` に入れる | なし |
| `finish(job_id, status, result, finished_at)` | 完了の情報 | `jobs` を更新し、`prune()` を呼ぶ | なし |
| `load(job_id)` | `job_id` | `jobs`・`events` を読む | `StoredJob` か `None` |
| `save_checkpoint(job_id, intervention_id, deadline, payload)` | ⑥ の承認待ち | `checkpoints` に入れる | なし |
| `take_checkpoint(job_id, intervention_id)` | 承認 ID | 1 回の書き込みで「読んで消す」 | 取り出せたら `payload`、もう無ければ `None` |
| `recover(now, error_event)` | 現在時刻・中断のイベント | `running` で承認待ちの無いジョブを `failed` にしてイベントを足す。承認待ちは期限で分ける | `RecoverReport` |
| `prune(keep=50)` | 残す数 | 完了ジョブを新しい順に `keep` 件残し、ほかを消す（イベントも） | 消した件数 |

使用例は例 1・例 2（§8.1）。

### 8.4 JobManager の変更

| メソッド | 変更 |
|---|---|
| `__init__(store=None)` | `store` を受け取る。`None` なら今どおりメモリだけ（既存のテストはこのまま動く） |
| `start()` | `store.save_job()` を呼ぶ。`Job` に `store` を渡し、`emit()`・`finish()` が保存も行う |
| `get(job_id)` | メモリに無ければ `store.load()` から `Job` を組み立てる（runner は無い。完了か ⑥ の承認待ち） |
| `confirm(job_id, intervention_id, approve, selected_option)` | 今の `InterventionBridge` で待つ承認を先に探す。無ければ `store.take_checkpoint()` を試し、取れたら新しいスレッドで `resume_support_action()` を走らせて `"resolved"` |
| `recover()`（新規） | `store.recover()` を呼び、⑥ の承認待ちに期限の見張りを付け直す |

使用例は例 2・例 3（§8.1）。

### 8.5 support_agent の変更

#### `run_support_agent_core(..., defer_action=None)`

| Input | Process | Output |
|---|---|---|
| 今の引数 ＋ `defer_action: Optional[Callable[[ActionRequest, Dict], str]]` | `defer_action` が渡され、⑥ で承認が要るとき: 本人確認を済ませたあと、承認を待たずに `defer_action(action, 状態)` を呼ぶ（承認待ちの保存と `intervention`（waiting）のイベントは呼ばれた側が行う）。`action_result` は「承認待ち」にして、残りの組み立てを終える | `SupportResult`（⑥ は未完了） |

`defer_action` を渡さなければ今どおり（CLI 相当・既存テスト・MCP サーバーの呼び方は変わらない）。渡すのはジョブの runner（`jobs._support_runner`）だけである。

#### `resume_support_action(payload, decision, emit)`（新規）

| Input | Process | Output |
|---|---|---|
| `payload`（保存した承認待ち）・`decision`（`"approve"` / `"reject"` / `"timeout"`）・`emit` | 承認なら `create_action_backend(dry_run=payload の値)` で実行先を作り直して実行する。拒否・期限切れなら実行しない。`intervention`（resolved / timeout）と action の完了のイベントを出す | 結果の辞書（`action_result` を書き換えたもの） |

使用例は例 2（§8.1）。

---

## 9. 設定・定数

| 名前 | 値 | 場所 | 説明 |
|---|---|---|---|
| `GRACE_JOB_DB`（環境変数） | 未設定なら `logs/jobs.sqlite3`（リポジトリ直下からの絶対パス） | `job_store.py` | 保存ファイル。空文字なら保存しない（今どおりメモリだけ） |
| `MAX_FINISHED_JOBS` | 50 | `jobs.py`（今ある） | メモリと保存の両方で、残す完了ジョブの数 |
| `intervention.default_timeout` | 300 秒 | `config/grace_config.yml`（今ある） | ⑥ の承認の期限。承認待ちに入った時刻から数える |
| 中断のイベントの文 | 「サーバーが再起動したため、この実行は中断しました。もう一度実行してください。」 | `jobs.py` | `type="error"` |

---

## 10. エクスポート

```python
# backend/app/core/job_store.py（予定）
__all__ = ["JobStore", "StoredJob", "RecoverReport", "default_store_path"]
```

---

## 11. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-12-21 | 初版（仕様書・許可待ち）。段階 A（保存・中断・つなぎ直し）と段階 B（Support ⑥ の承認からの再開） |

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
    AJ --> SS["sessionStorage"]
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class MAIN,JM,API,JS,IB,SA,ACT,SQL,UI,AJ,SS default
```
