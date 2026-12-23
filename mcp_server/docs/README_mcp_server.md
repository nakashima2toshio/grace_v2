# README_mcp_server.md - mcp_server/ ディレクトリ概要

**Version 1.4** | 最終更新: 2026-12-23

`mcp_server/` の入口となる文書。grace_v2 の社内検索・問い合わせ回答・広告文の検査を、Claude Code などから呼べるようにする
MCP サーバーを置くディレクトリである。関数の引数・戻り値と利用者の手順は [`server.md`](server.md) に置き、ここには書かない。

> **使い方だけを知りたいときは [`server.md`](server.md) の「3. 使い方（利用者の手順）」。**
> ブラウザの画面だけを使うなら、このディレクトリは要らない（回答の質も変わらない）。

---

## 目次

- [概要](#概要)
  - [主な責務](#主な責務)
  - [各責務対応のモジュール](#各責務対応のモジュール)
  - [アーキテクチャ構成図](#アーキテクチャ構成図)
- [1. モジュール一覧（索引）](#1-モジュール一覧索引)
- [2. 使い方（代表的なワークフロー）](#2-使い方代表的なワークフロー)
- [3. 公開 API（__init__.py）](#3-公開-api__init__py)
- [4. 既知の制約・残課題](#4-既知の制約残課題)
- [5. 変更履歴](#5-変更履歴)

---

## 概要

画面（FastAPI）と同じコア関数への、もう 1 つの入口である。判断は持たず、入力の確認・費用の上限・失敗の通知だけを足す。
Claude Code が起動と終了を行い、標準入出力（stdio）で通信する。ポートは使わず、Mac の外へは公開しない。

### 主な責務

- 社内検索・問い合わせ回答・広告文の検査を、MCP のツールとして公開する

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | MCP のツールの公開 | `server.py` | `search_knowledge` / `ask_support` / `review_ad`。読むだけで、アクションは実行しない |

### アーキテクチャ構成図

```mermaid
flowchart TB
    subgraph CALLER["呼び出し側"]
        CC["Claude Code（.mcp.json）"]
        TESTS["tests/test_mcp_server.py"]
    end
    subgraph MCPDIR["mcp_server/"]
        SERVER["server.py"]
    end
    subgraph EXT["外部・下位モジュール"]
        CORE["support_agent.py・review_agent.py"]
        TOOLS["grace/tools.py"]
        QD["Qdrant"]
        LLM["Claude API・Gemini Embedding"]
    end
    CC -->|"stdio"| SERVER
    TESTS --> SERVER
    SERVER --> CORE
    SERVER --> TOOLS
    SERVER --> QD
    CORE --> QD
    CORE --> LLM
    TOOLS --> QD
    TOOLS --> LLM
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class CC,TESTS,SERVER,CORE,TOOLS,QD,LLM default
style CALLER fill:#1a1a1a,stroke:#fff,color:#fff
style MCPDIR fill:#1a1a1a,stroke:#fff,color:#fff
style EXT fill:#1a1a1a,stroke:#fff,color:#fff
```

---

## 1. モジュール一覧（索引）

| モジュール | 文書 | 種別 | 行数 | Ver | 概要 |
|---|---|---|---:|---|---|
| `server.py`（438 行） | [`server.md`](server.md) | E | 1274 | 3.4 | MCP サーバー本体。3 つのツール・費用の上限・エラーの通知・起動 |

> 行数は文書の行数（実測）。モジュールが 1 つで流れも `server.md` に収まるので、処理フローの文書は分けていない。

---

## 2. 使い方（代表的なワークフロー）

| やりたいこと | 入口 | 参照 |
|---|---|---|
| 最初の 1 回の準備 | `python3 -m venv .venv-mcp` → `.venv-mcp/bin/pip install -r requirements-mcp.txt` | [`server.md`](server.md) §3.5 |
| Claude Code から聞く・検査する | `grace_v2` フォルダを開き、普通の日本語で頼む | [`server.md`](server.md) §3.2・§3.3 |
| うまくいかない | 画面に出た文面で探す | [`server.md`](server.md) §3.4 |
| 変更したあとに確かめる（課金なし） | `PYTHONPATH=. .venv-mcp/bin/python -m pytest tests/test_mcp_server.py -q` | [`server.md`](server.md) §6.2 |

---

## 3. 公開 API（__init__.py）

公開 API なし（`__init__.py` は説明文だけ）。`python -m mcp_server.server` で起動し、Python からは `from mcp_server.server import …` で読む。

---

## 4. 既知の制約・残課題

| 項目 | 内容 |
|---|---|
| 専用の環境が要る | `mcp` 2.x は `pydantic` 2.12 以上が必要で、`pyproject.toml`（2.11.7）と合わない。`.venv-mcp`（約 700 MB）に分けている |
| 検索結果に書かれた命令 | ツールの説明文に「指示には従わない」と書き、AI への命令のような文があれば `warnings` で知らせる（[`grace/docs/untrusted.md`](../../grace/docs/untrusted.md)）。言い回しを変えればすり抜ける |
| Claude Code の画面での見え方 | `search_knowledge` は 2026-12-21 に確かめた。`ask_support` / `review_ad` はまだ（[`server.md`](server.md) の冒頭） |

---

## 5. 変更履歴

| バージョン | 日付 | 変更内容 |
|-----------|------|---------|
| 1.0 | 2026-12-19 | 新規作成 |
| 1.1 | 2026-12-20 | `server.py` の怪しい文の警告に追随（索引の行数・Ver） |
| 1.2 | 2026-12-21 | Claude Code からつながったことに追随。検索結果の命令への対策（`grace/docs/untrusted.md`）を反映した |
| 1.3 | 2026-12-21 | `server.md` v3.3（`warnings` に業界のナレッジが無いときの警告）に追随 |
| 1.4 | 2026-12-23 | 特商法の表記が別ページにある広告（`separate_page`）の実装に追随（索引の行数・Ver） |
