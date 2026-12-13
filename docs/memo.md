# 一時作業メモ (memo.md)

## 完了済みタスク (Report.md 精査・改修 & 追加要望反映)
- [x] **Phase 1: 翻訳・辞書・音声認識の品質直結バグ修正**
  - [x] FuguMT (`ja -> en`) の EOS トークン `</s>` 欠落修正と `beam_size=1` 高速化 (`core/translator.py`)
  - [x] 辞書部分一致破壊の解消（境界正規表現コンパイル、危険ルール削除、一般漢字語の誤抽出・誤マッチ防止、Sudachi スレッドロック保護） (`dicts/term_replacements.txt`, `core/dictionary.py`)
  - [x] 相手トラックの `hint_lang="en"` 固定撤廃と単一言語選択時の直接ルーティング (`main.py`, `core/asr_engine.py`)
  - [x] Silero VAD の無条件 RMS フォールバック撤去とヒステリシス・最小発話長ガード・8秒分割 (`core/vad.py`, `main.py`)
- [x] **Phase 2: 4段オーディオ DSP チェーン & セキュリティ・UIライフサイクル修正**
  - [x] 4段オーディオ DSP チェーン（ソフトニー・ノイズゲート、中音域EQ、スプリットバンド・ディエッサー、AGCコンプレッサー＆リミッター）の実装と統合 (`core/audio/dsp.py`, `main.py`)
  - [x] Web サーバーの履歴クリア同期 (`clear_history`)、ワンタイムトークン認証 (`HttpOnly Cookie`)、空きポート自動フォールバック、コピー機能・SSE 状態バッジ修正 (`ui/web_server.py`)
  - [x] セッション世代管理 (`_session_id`)、有界キュー (`maxsize=8`)、`on_stop_meeting` 個別例外保護 (`main.py`)
  - [x] 起動時のマイク設定上書きバグ修正、デバウンス・アトミック保存、ポータブル版でのアップデータ誤起動防止 (`ui/control_panel.py`, `ui/overlay_window.py`)
- [x] **Phase 3: インストーラー・ポータブルビルド (Python 3.14 統一)・CI・ドキュメント整備**
  - [x] OneDrive 回避先をユーザーホーム直下 `~/hayamimi-polyglot` に統一し、アンインストーラー不要（フォルダ削除のみで完結）を維持 (`installer_gui.py`, `setup.ps1`, `setup.sh`)
  - [x] Windows / macOS ポータブル版および CI の Python 3.14 (`3.14.10`) 完全統一 (`scripts/build_portable_win.py`, `scripts/build_portable_mac.py`, `.github/workflows/ci-release-portable.yml`)
  - [x] `Third_Party_Notices.md` の補完と、`README.md` / `SECURITY.md` / `languages.md` の上品で誠実な表現への統一
  - [x] `test_polyglot_suite.py` の拡充と全テスト検証
- [x] **Smart App Control (SAC) 対策・署名保護の強化**
  - [x] 案1: Windows ポータブル版を Python Software Foundation 公式デジタル署名付き Python 3.14 (NuGet) に刷新 (`scripts/build_portable_win.py`)
  - [x] 案2: 不要な未署名バイナリ（他アーキテクチャの PortAudio DLL、NumPy テスト用 .pyd、pip スタブ）の自動削除機構を実装 (`scripts/build_portable_win.py`)
  - [x] 案3-A: `README.md` に Windows 11 Smart App Control / SmartScreen 向けの ZIP プロパティ「許可する (Unblock)」手順を上品・明瞭に追記
  - [x] 再配布ライセンス要件 (PSFL v2) の確認と `Third_Party_Notices.md` への反映
- [x] **ワンライナー実行時エラー (Invoke-Expression: 予期しない属性 CmdletBinding) の解消**
  - [x] 原因特定: `setup.ps1` の UTF-8 BOM (`\uFEFF`) が `Invoke-RestMethod` 時に文字列先頭に残り、PowerShell 5.1 の `param()` パースが破壊されていた
  - [x] 修正: `setup.ps1` を純粋な UTF-8（BOMなし）に修正し、`[CmdletBinding()]` / `param()` をスクリプトの1行目に配置してパースを完全安定化
- [x] **外部通信ゼロ（完全オフライン推論）の機械的自動検証テスト (Network Isolation Guard) の実装**
  - [x] 低レベルソケット API（`connect`, `connect_ex`, `sendto`, `getaddrinfo`, `gethostbyname`）を監視・遮断する `network_isolation_guard` を作成
  - [x] 意図的な外部接続・外部DNS解決の能動的ブロック性能をテスト検証
  - [x] 7言語ASR、7言語NMT翻訳、およびエンドツーエンド推論パイプライン（Audio ➔ VAD ➔ DSP ➔ ASR ➔ Dict ➔ NMT）全体を完全ネットワーク遮断下で実行し、外部通信 0 回（ゼロリーク）をアサート
  - [x] `test_polyglot_suite.py` を全9テスト構成に拡張し、全テスト 100% PASS を実機確認
  - [x] `README.md`、`SECURITY.md`、`CONTRIBUTING.md` に自動検証仕様を追記
- [x] **GitHub ブランチ保護ルール設定 (パターンA) & PR #13 安全マージ**
  - [x] PR #13 (onnxruntime 1.31.1, PySide6-Essentials 6.12.0) の互換性確認・マージ完了
  - [x] `main` ブランチ保護ルールの適用: 強制プッシュ禁止 (allow_force_pushes=false)、ブランチ削除禁止 (allow_deletions=false)、直接プッシュ許可の軽量安全構成で「Your main branch isn't protected」警告を解消

## NPU モード（Intel NPU / Windows 専用）— feature/npu-mode
- [x] PoC: 全 ASR エンジン（ReazonSpeech / Parakeet v3 / SenseVoice）が Intel NPU で CPU 版と同等精度（FLEURS 各言語 40〜58 本、差は ±1.4pt 以内）
- [x] SenseVoice の fp16 桁あふれ（LayerNorm の `Pow`）を入力スケーリングで解決（zh CER 20.9% → 6.6%）
- [x] `core/npu/`（NumPy 前処理・3 エンジン・アドオン自動展開・署名検証）と `asr_engine.py` への CPU 先行 → NPU 切り替え
- [x] ZIP を `addons/` に入れるだけで次回起動時に自動展開（manifest ハッシュ固定・zip-slip 防止・署名検証・SAC 対策）
- [x] コントロールパネルの推論デバイス欄、`--device`、`config.asr.device`、`setup.ps1 -WithNpu`
- [x] `scripts/build_npu_models.py` / `build_npu_addon.py` / `fetch_npu_addon.py` / `eval_npu.py`、`test_npu_suite.py`
- [ ] 他世代 NPU（Meteor Lake / Lunar Lake）での実機検証（検証は Arrow Lake のみ）
- [ ] Teams 等と同時使用時の NPU 競合・遅延の実測
- 詳細: `docs/npu_design.md`（末尾に実装での確定事項とリリース手順）


## SAC 対策全面見直し・Python 3.14 完全統一仕上げ・NPU/CI 不整合修正 (2026-11-26)
- [x] SAC 強制モード (`VerifiedAndReputablePolicyState = 1`) 実機検証により、`sherpa-onnx 2.0.2/2.0.3` と `ctranslate2 4.9.1` がブロックされることを特定し、通過確認済みのバージョン群で `requirements.txt` を `==` ピン留め (`scripts/build_portable_mac.py` も自動同期化)
- [x] `scripts/build_portable_win.py`: `python/Scripts/` 内の不要な未署名 CLI `.exe`/`.dll`（43個）の自動削除と、`verify_portable_signatures()` による Authenticode 署名・ホワイトリスト機械検査を追加
- [x] Python 3.14 完全統一仕上げ（CI ワークフローの `--python 3.14` 明記、`start.sh` の同梱 3.14 厳格利用、NPU ドキュメント統一）
- [x] NPU・オーディオ・インストーラーの不具合修正（`addons.py` の起動競合解消、`asr_engine.py` の NPU 連続エラー時 CPU 自動フォールバック、`list_audio_processes` の出力デバイス不在時 `COMError` 防護、`installer_gui.py` への NPU 追加チェックボックス実装、`setup.ps1` リモート CLI コード取得対応）
- [x] `ci-release-portable.yml` に `pull_request` トリガーと全テストスイート自動検証を追加
- [x] **新バージョン公開時の SAC 事前検知自動化 (案A + 案B)**
  - [x] 案A: `scripts/check_sac_trust.py`（動的 import + `WinVerifyTrust` 署名検査 + `MpCmdRun.exe -TrustCheck` による Defender ISG クラウド評価照会）を実装し、`ci-release-portable.yml` および `scripts/build_portable_win.py` に統合（現行環境 PASS=0 / `ctranslate2==4.9.1` FAIL=1 実機検証済み）
  - [x] 案B: `.github/dependabot.yml` に `cooldown: default-days: 7` を追加し、公開直後の未評価 wheel の即時 PR 化を防止

## 日本語対話向け ASR 3モデルの検証と Haas-ja-v1.0-dialogue 任意オプション統合 (2026-12-13)
- [x] DeNA AI 3モデル（`nemotron-3.5-asr-streaming-0.6b-ja-dialogue`, `parakeet-tdt_ctc-0.6b-ja-dialogue`, `Haas-ja-v1.0-dialogue`）の仕様・ライセンス・CPU RTF・RAM・互換性検証および実機 A/B ベンチマーク完了
- [x] `scripts/download_models.py` に GitHub Releases アセット優先取得 ＋ Hugging Face フォールバックの `ensure_haas_ja_model()` / `--with-haas-ja` を実装
- [x] `core/asr_engine.py`, `main.py`, `ui/control_panel.py`, `config.default.json` に `ja_model` 動的切替（`reazon` / `haas_ja_dialogue`）と未導入時案内を実装
- [x] `installer_gui.py`, `setup.ps1` (純粋 7-bit ASCII 維持), `setup.sh` (LF 維持), `Third_Party_Notices.md`, `test_polyglot_suite.py` を更新
- [x] GitHub Release (`v1.0.5`) への `hayamimi-polyglot-ja-haas-dialogue-v1.0-onnx.zip` 配布および `main` へのプッシュ・リリース実施

## `docs/Report/Report.md` 指摘事項の選定と一括改修 (2026-12-13)
- [x] **Accuracy / Bugfixes**: B1 (西→仏誤判定/機能語スコア), B2 (Moonshine `<0xHH>` byte-fallback UTF-8復元), B3 (`transcribe_pcm_with_lang` で競合排除), B7 + P4 (辞書言語別化とホットワード空時Sudachiスキップ), B14 (Parakeet言語返却 & Translatorロードエラーログ)
- [x] **Performance / Stability**: P1 (トラック別直前言語優先 & Latin時Moonshineスキップ), B5 + P2 (有界世代キュー & FuguMT先行段階返却), B4 (モデル切替非同期化), B6 (マイクコールバック `SimpleQueue` 分離), B8 (6〜8s低エネルギー点分割), B9 (`asr.threads` / `asr.vad_threshold` 読込), B10 (手動更新確認ボタン), B11 + P6 (SSE `_offer_queue` & DOM100件上限・コピー時組み立て)
- [ ] 見送り（5件）: B12 (`eval_npu.py`), B13 (フォールバックリサンプラー), P3 (Nemotron パディング短縮), P5 (NPU ロック細分化), B14一部 (`static_terms`/`generate_hotwords_file`削除)
