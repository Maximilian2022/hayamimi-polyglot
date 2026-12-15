# 長期記憶・設計決定事項 (memory.md) - Hayamimi Polyglot

## プロジェクト概要
- **リポジトリ名**: `hayamimi-polyglot`
- **GitHub**: `https://github.com/Maximilian2022/hayamimi-polyglot` (Public)
- **ベースプロジェクト**: [oboroge0/hayamimi](https://github.com/oboroge0/hayamimi) (MIT License) の多言語・多モデル拡張フォーク
- **ミッション**: 一般的なビジネスノートPC（Core i5 / Ryzen 5、内蔵GPUのみ、RAM 8〜16GB）の CPU のみで軽快に動作する、ビジネス会議・商談向けリアルタイム多言語同時通訳支援システム。
- **基本原則**: ローカル完結動作、音声データ非保存（メモリ内処理後破棄）、推論パイプライン外部通信なし、商用利用可能なライセンス構成（Apache 2.0 / MIT / BSD / CC-BY 4.0 等）。

---

## 1. コアアーキテクチャ & モジュール構成

```
hayamimi-polyglot/
├── core/
│   ├── asr_engine.py       # ReazonSpeech / Parakeet TDT v3 / Moonshine Zh / Nemotron 3.5 (INT8 ASR)
│   ├── moonshine_asr.py    # Moonshine v2 5-graph 汎用増分推論ランナー (MIT)
│   ├── vad.py              # Silero VAD (ONNX, ヒステリシス付き発話区間検出)
│   ├── translator.py       # CTranslate2 INT8 (SMaLL-100 多言語相互翻訳 & FuguMT ja->en)
│   ├── dictionary.py       # Instant Hotwords 抽出 & SudachiPy 形態素・音韻照合後処理エンジン
│   └── audio/
│       ├── dsp.py          # 4段オーディオ DSP チェーン (Gate -> Mid-EQ -> De-Esser -> AGC Comp)
│       ├── dual_capture.py # デュアルトラック管理 (マイク + 相手アプリ音声の2スレッド並行処理)
│       ├── win_loopback.py # Windows WASAPI Process Loopback ラッパー
│       ├── _win_loopback_impl.py # WASAPI Process Loopback 実装 (AUTOCONVERTPCM 16kHz 優先)
│       └── mac_loopback.py # macOS CoreAudio / BlackHole 2ch 仮想オーディオ取得
├── ui/
│   ├── control_panel.py    # タスクトレイ常駐 + コントロールパネル (デバウンス・アトミック設定保存)
│   ├── overlay_window.py   # 最前面・クリックスルー・画面共有ステルス対応透過字幕
│   └── web_server.py       # 127.0.0.1 限定・ワンタイムトークン認証付き SSE 共有ビュー
├── dicts/                  # ビジネス用語・上場企業名・置換ルール辞書
├── models/                 # AIモデル配置ディレクトリ
├── scripts/
│   ├── download_models.py  # 必須 INT8 モデル一括ダウンロード・検証スクリプト
│   ├── check_sac_trust.py  # Windows 11 Smart App Control 署名 & Defender ISG 信頼度検査スクリプト
│   ├── build_portable_win.py # Windows ポータブル ZIP ビルド (CPython 3.14.10 同梱)
│   └── build_portable_mac.py # macOS ポータブル ZIP ビルド (CPython 3.14.10 & arm64 wheels 同梱)
├── docs/
│   ├── languages.md        # 言語・モデル相関仕様書
│   ├── memory.md           # 長期記憶・設計決定事項
│   ├── memo.md             # 一時作業メモ
│   └── remediation_history.md # 変更・改修履歴
├── main.py                 # アプリケーションエントリポイント
├── installer_gui.py        # クロスプラットフォーム (Win/Mac共通) PySide6 GUIインストーラー
├── setup.ps1               # Windows 11 向けセットアップランチャー (7-bit ASCII: PS 5.1 直接実行 & irm|iex 両対応)
├── setup.sh                # macOS 向けセットアップランチャー (LF)
├── start.bat / start.sh    # 起動ランチャー
├── test_polyglot_suite.py  # 総合検証テストスイート (全8テスト)
└── version.txt             # セマンティックバージョニング (1.0.7)
```

---

## 2. 主要機能と設計決定事項

### ① 最大5言語の同時並行相互通訳（マルチキャスト翻訳）
- **翻訳エンジン**: SMaLL-100 (330M INT8, `beam_size=3`, 旧 M2M-100 フォールバック付) ＋ FuguMT (`ja -> en`)。
- **FuguMT EOS トークン明示**: MarianMT 系 CTranslate2 モデルの仕様に合わせ、入力トークン末尾に `+ ["</s>"]` を付与し、`beam_size=1`（Greedy Decoding）で高速かつ繰り返し暴走のない安定した英文翻訳を生成。
- **マルチキャスト処理**: 1つの発言に対し、UIで選択された残り全言語（最大4言語）へ `translate_batch` により並行翻訳出力。

### ② 4段オーディオ DSP 前処理チェーン (`core/audio/dsp.py`)
- 音声が ASR エンジンに渡される前段で、追加外部ライブラリなし（ベクトル化 NumPy のみ、処理時間約 0.3ms）で以下の 4 段処理を実施：
  1. **ソフトニー・ノイズゲート**: `-48dBFS` 以下の空調・PCファン等の定常フロアノイズを減衰。
  2. **中音域イコライザー (Mid-range Presence EQ)**: 85Hz 未満の低域ハムノイズを減衰させ、子音・母音の明瞭度に関わる 1.8kHz 中心の中音域を `+2.0dB` ブースト、7.5kHz 以上をロールオフ。
  3. **スプリットバンド・ディエッサー (De-Esser)**: 4.2kHz〜7.6kHz 帯の歯擦音エネルギー突出を検出し、動的に最大 `-6dB` 抑制してマイク近接時の耳障りな高域ピークを緩和。
  4. **自動ゲイン制御 (AGC) コンプレッサー＆リミッター**: アクティブ音声の80パーセンタイルをターゲット `-17dBFS`（最大 `+12dB`）へ引き上げ、`-12dBFS` 以上の過大入力を 3:1 で圧縮、最後に `±0.95` ソフトニーリミッターでクリッピングを防止。

### ③ 画面共有ステルス表示と適用検証
- **Windows 11**: Win32 API `SetWindowDisplayAffinity(hWnd, WDA_EXCLUDEFROMCAPTURE [0x11])`
- **macOS (12〜15)**: Cocoa Objective-C ランタイム `NSWindow.sharingType = 0` (`NSWindowSharingNone`)
- `OverlayWindow.apply_stealth()` で戻り値を確認し、万が一 OS 側でステルス適用が失敗した場合はステータスに「⚠️ ステルス保護失敗」を表示。

### ④ デュアルトラックキャプチャとリサンプリング品質
- **Windows**: `sounddevice.WasapiSettings(auto_convert=True)` によるマイクキャプチャ（Track 1）と、WASAPI Process Loopback（`AUTOCONVERTPCM` で `16000Hz / 1ch` 直接取得を最優先、フォールバック時は移動平均アンチエイリアシングフィルタ付きリサンプル）による相手アプリ音声キャプチャ（Track 2）。
- **macOS**: 物理マイク（Track 1）と CoreAudio / BlackHole 2ch 仮想オーディオデバイス（Track 2）。
- **Silero VAD**: 無条件の RMS エネルギーフォールバックを廃し、Silero VAD 確率判定＋ヒステリシス（開始 `0.45`、継続 `0.30`）＋最小有声フレーム数ガード（4フレーム以上）により、打鍵音や定常雑音での誤発火を防止。長尺発話は 8 秒（250フレーム）で自動区切り。

### ⑤ Instant Hotwords ＆ ビジネス辞書（SudachiPy 確定後処理エンジン）
- **ASR探索と後処理の分離**:
  - ReazonSpeech は最速・脱落のない **Greedy Search** で動作させ、専門用語・表記ゆれ・同音異義語の補正は認識確定テキストに対して **SudachiPy（形態素解析・SudachiDict-Full）を用いた確定後処理エンジン** で実施。
- **単語境界保護と誤置換防止**:
  - `term_replacements.txt` から一般英語と衝突する短語（`rest`, `mom`, `teams`, `zoom`, `slack`, `cs`, `パース`）を除外。
  - ASCII ルールには `(?<![A-Za-z0-9])...(?![A-Za-z0-9])`、短いカタカナルールには `(?<![\u30a0-\u30ffー])...(?![\u30a0-\u30ffー])` の境界正規表現を事前コンパイルし、`agenda` ➔ `ageNDA` や `リソース` ➔ `リSaaS` のような部分一致破壊を防止。
  - アジェンダからのキーワード抽出は「固有名詞・カタカナ語・英数字」に限定し、音韻（読み）ファジーマッチもカタカナ語同士に限定することで、一般漢字語（「会議」「開発」等）の誤置換を防止。
  - SudachiPy の初期化・`tokenize()` は `threading.Lock()` で保護し、非日本語テキスト（欧文等）では形態素解析をスキップ。

### ⑥ クラウド同期フォルダ（OneDrive / iCloud）回避とアンインストール容易性
- ドキュメントフォルダが OneDrive や iCloud Drive の同期下にある場合、隠しフォルダ（`AppData` 等）ではなく、エクスプローラーや Finder からすぐ見えるユーザーホーム直下の **`C:\Users\<ユーザー名>\hayamimi-polyglot`（`$HOME/hayamimi-polyglot`）** に統一。
- レジストリ変更を行わないため、**「そのフォルダを削除するだけでアンインストールが完結する」** シンプルな運用を維持。

### ⑦ Python 3.14 完全統一 & Smart App Control (SAC) 対策
- `.python-version`、CI ワークフロー（`.github/workflows/ci-release-portable.yml`, `npu-addon.yml`）、セットアップ（`setup.ps1`, `setup.sh`, `installer_gui.py`）、ポータブル版（`scripts/build_portable_win.py`, `scripts/build_portable_mac.py`, `start.sh`）のすべてを **Python 3.14 (`3.14.10` / `cp314`)** に完全統一。
- **依存バージョンの SAC 通過ピン留め (`==`)**:
  - Windows 11 の Smart App Control（強制モード: `VerifiedAndReputablePolicyState = 1`）は、MOTW の有無にかかわらず未署名の `.pyd` / `.dll`（`sherpa-onnx`, `ctranslate2` 等）を Microsoft ISG クラウドレピュテーションで判定する。
  - 実機検証にて、リリース直後の wheel（例: `sherpa-onnx 2.0.2 / 2.0.3`, `ctranslate2 4.9.1`）は ISG 未評価のため SAC にブロックされることを確認。
  - これを防ぐため、`requirements.txt` は `>=` ではなく **SAC 実機通過を確認済みのバージョンに `==` でピン留め** し（推移依存の `sherpa-onnx-core`, `pydantic-core`, `cffi`, `psutil` を含む）、Dependabot PR 到着時に検証してから更新する運用とする。`build_portable_mac.py` も `requirements.txt` から直接読み取って自動同期する。
  - **Dependabot クールダウン (`cooldown: default-days: 7`) & Defender ISG 自動検査 (`scripts/check_sac_trust.py`)**:
    - `.github/dependabot.yml` に 7 日間のクールダウンを設定し、PyPI 公開直後で Microsoft ISG 評価が未確立な wheel の即時 PR 化およびゼロデイのサプライチェーン汚染を抑制（セキュリティアップデートはクールダウン対象外で即時通知）。
    - `scripts/check_sac_trust.py` により、動的 `import` 確認、`WinVerifyTrust` による Authenticode 署名検査、および `MpCmdRun.exe -TrustCheck` による Microsoft Defender ISG クラウド信頼度照会（`File is Trusted` vs `not a known good file`）をローカル開発・CI PR 検証・Windows ポータブルビルド時に自動実行。
- **Windows ポータブル版の公式 PSF デジタル署名化 & 署名機械検査**:
  - Windows ポータブル版の Python ランタイムには **Python Software Foundation (PSF) 公式デジタル署名付き NuGet パッケージ（`python.3.14.10.nupkg`）** を使用。
  - 不要な `python/Scripts/`（43個の未署名 CLI `.exe`/`.dll`）、他アーキテクチャの PortAudio DLL、NumPy テスト用 `.pyd`、pip スタブをビルド時に自動削除。
  - `verify_portable_signatures()` により、「未署名 `.exe` が 0 個であること」「Python 本体・VC++・PySide6・onnxruntime の署名がすべて `Valid` であること」「未知の未署名バイナリが増えていないこと」を CI ビルド時に強制検査。
- ポータブル版で「⚙️ モデル追加/更新」ボタンを押した際は、`python/python.exe` の存在も含めて判定し、バンドル環境保護のため案内ダイアログを表示。

### ⑧ セッション世代管理とローカル Web サーバー保護
- **セッション世代管理 (`_session_id`)**: 会議停止・履歴クリア時に世代番号をインクリメントし、バックグラウンドキューに残っていた旧セッションの遅延認識・翻訳結果が停止後の画面や議事録に混入するのを防止。
- **Web サーバー (`127.0.0.1`)**:
  - ポート 8844 が使用中の場合は `8845〜8854` の空きポートへ自動フォールバック。
  - 起動ごとに `secrets.token_urlsafe(24)` でワンタイムトークンを生成し、`/view?token=...` で HttpOnly Cookie を発行して `/view` および `/events` を保護。
  - `clear_history()` により、コントロールパネルでの履歴クリア・会議停止時に Web サーバー内のメモリ履歴およびブラウザ画面の DOM も即時クリア。
  - SSE 配信は `_offer_queue` により `QueueFull` 例外を抑止し、ブラウザ DOM カードも最新 100 件を上限に整理。

### ⑭ リアルタイム推論パイプライン品質・性能改善 (`Report.md` 対応, 2026-12-13)
- **スレッドセーフ言語解決 & 直前言語優先 (`B1`, `B3`, `P1`)**:
  - `BusinessASREngine.transcribe_pcm_with_lang()` が `(text, lang)` のタプルを返し、`SessionWorker._detect_src_lang` は選択中言語のみを候補として固有文字＋機能語スコアで判定（`é` 等による西→仏誤爆・トラック間 `last_detected_lang` 競合を根絶）。
  - トラック別直前確定言語 (`_track_last_lang`) を優先プローブし、文字種確認を通れば 1 回の推論で確定させて CPU 負荷を削減。
- **Moonshine byte-fallback & 言語別辞書・Sudachi 最適化 (`B2`, `B7`, `P4`)**:
  - `MoonshineStreamingRecognizer._decode_ids` で `<0xHH>` バイト列を UTF-8 復元（希少漢字欠落解消）。
  - 辞書後処理を言語別に制御し（和文静的置換・Sudachi 形態素解析は `ja` かつホットワード登録時のみ）、非日本語誤爆と不要ロックを排除。
- **非同期モデル切替・有界段階翻訳・音声コールバック分離 (`B4`, `B5`, `B6`, `B8`, `B9`, `B10`, `B11`, `P2`, `P6`)**:
  - UI 操作時の言語・モデル切替を世代管理付きバックグラウンドスレッド化。
  - `LocalTranslator` を有界キュー（上限 4）・世代キャンセル化＋FuguMT 先行返却化。
  - マイク PortAudio コールバックを `SimpleQueue.put` のみに分離し、長尺発話の 8 秒分割は 6〜8 秒窓内の最小エネルギー点で実施。`asr.threads` / `asr.vad_threshold` 設定読込と手動更新確認ボタン（起動時通信なし）を接続。
- **Silero VAD v6.3 刷新 (`core/vad.py`, `scripts/download_models.py`, 2026-12-15)**:
  - `silero_vad_16k_op15.onnx`（v6.3, 1.19 MB, MIT, If ノード 0）を標準採用し、`state (2, 1, 128)` + 64 サンプル文脈連結 `(1, 576)` 入力・スカラー `sr` に対応（旧 v4 `h/c` API への自動フォールバック互換も維持）。`download_models.py` で 1 MB 未満の旧 v4 `silero_vad.onnx` を検出した場合は自動的に v6.3 へアップグレードする。`v5.1.2`（2.22 MB）との実機 A/B 比較（日本語通常・小声 -18dB・SNR 10dB・速度・サイズ・非発話 6 種）の結果、ロード 6.7 ms vs 62.3 ms、推論 0.0889 ms vs 0.1143 ms、日本語検知率ともに上回るため `v6.3 (16k_op15)` を維持判定とした。
- **SMaLL-100 INT8 移行 (`core/translator.py`, `scripts/download_models.py`, 2026-12-15)**:
  - 多言語翻訳エンジンを `M2M-100 418M INT8`（473 MB）から `SMaLL-100 INT8`（`solavr/small100-ctranslate2-int8`, MIT, 328 MB, `beam_size=3`）へ置き換え（旧 `mojicast-m2m100-ct2` 存在時は後方互換＆`download_models.py` 実行時に自動削除）。`SMaLL-100` は `[f"__{tgt}__"]` のみを入力先頭に付与し `target_prefix` を使わない仕様で、`intra_threads=2` 実運用条件下でも旧 M2M(`b=1`) より平均約 1.23 倍速（378 ms vs 464 ms）・容量 -145 MB・RAM -150 MB・ロード約 6 倍速を実現。

### ⑨ 外部通信ゼロ（完全オフライン推論）の機械的自動検証 (Network Isolation Guard)
- **課題**: 「完全オフライン・外部通信ゼロ」と謳うだけでなく、第三者や情シス部門に対して機械的・客観的にそれを証明・保証する必要がある。
- **実装方針**:
  - `test_polyglot_suite.py` 内に、Python の低レベルソケット API（`connect`, `connect_ex`, `sendto`, `getaddrinfo`, `gethostbyname`）を監視・遮断するコンテキストマネージャー `network_isolation_guard` を配備。
  - ローカルループバック（`127.0.0.1`, `localhost`）以外の外部 IP / 外部ドメインへの接続要求が発生した瞬間に `NetworkLeakError` で即座に遮断・テスト失敗させる。
  - 7言語 ASR、7言語 NMT、およびエンドツーエンド推論パイプライン（Audio ➔ VAD ➔ DSP ➔ ASR ➔ Dict ➔ NMT）の全行程をこの隔離環境下で実行し、外部通信 0 回（ゼロリーク）であることをコミットごとに自動テストで検証・証明。

### ⑩ GitHub ブランチ保護ポリシー (パターンA: 軽量事故防止型) & PR 自動検証 CI
- **設定内容**:
  - `allow_force_pushes: false`: `git push --force` による履歴誤上書き・破壊の防止。
  - `allow_deletions: false`: `main` ブランチの誤削除防止。
  - `required_pull_request_reviews: null`: 開発・修正の身軽さを損なわないよう、管理者の直接プッシュ権限は維持。
- **PR 自動検証 CI**: `ci-release-portable.yml` に `pull_request` トリガーを設定し、PR 時にも Windows / macOS（Python 3.14）でのワンライナー構築・全9テスト（`test_polyglot_suite.py`）・NPU テスト（`test_npu_suite.py`）・ポータブル署名監査を自動実行（Release アップロードは非 PR 時のみ実行）。

### ⑪ Intel NPU モード（オプトイン）とドキュメント上の維持事項
- **Intel NPU モード**: CPU モードの軽快さ・無依存性を一切変えず、Windows + Intel NPU 環境でのみオプトイン動作（日本語 `ReazonSpeech`・欧米 `Parakeet v3` が NPU 対象。中国語・韓国語は CPU 動作）。CPU 先行起動 ➔ バックグラウンド NPU コンパイル切替 ➔ 推論連続エラー時は自動で CPU 認識器へフォールバック。OpenVINO 読み込み時は `OPENVINO_TELEMETRY=0` を強制し、`--no-deps` 同梱によりテレメトリモジュールを含めない。
- **ドキュメント維持ルール**: `README.md` 13行目の「`…CPU のみで軽快に動作することを目指して設計されています。目標です。`」という表現はユーザーによる意図的な記述であるため、変更・削除せずそのまま維持すること。

### ⑫ 非中華系・商用可 ASR 構成への刷新（アジア圏ハイブリッド構成）
- **ポリシー**: ビジネスリスク低減のため、中華系モデル（旧 SenseVoice Small / Alibaba）を完全排除し、非中華系かつ商用利用可能なモデルのみで全 7 言語を構成する。
- **中国語 (`zh`)**: **Moonshine Streaming Tiny Zh (`moonshine-streaming-tiny-zh-onnx`, MIT License)** を `core/moonshine_asr.py`（`onnxruntime` 5-graph 増分ランナー、約 48MB / RAM +83MB / RTF ~0.019）で駆動。
- **韓国語 (`ko`)**: **NVIDIA Nemotron 3.5 ASR Streaming 0.6B (`sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-1120ms-int8`, OpenMDW-1.1)** を `sherpa_onnx.OnlineRecognizer`（`feature_dim=128`、末尾 1.2s 無音パディング）で駆動。
- **将来 Moonshine KO Streaming (MIT) への自動優先切替**: `core/asr_engine.py` の `_init_ko()` は `models/sherpa-onnx-moonshine-streaming-*-ko*`（`from_moonshine_v2`）または `models/moonshine-streaming-*-ko*`（`MoonshineStreamingRecognizer` 5-graph）が存在する場合は Nemotron より優先ロードする設計とし、公開後のシームレスな乗り換えに対応。
- **多言語自動ルーティング (`Strategy B`)**: 韓国語がアクティブかつ Nemotron 使用時は `language="auto"` プローブにより他言語への誤ハングル出力を抑制し、併せて `nem_auto_hint` と ReazonSpeech/Moonshine-zh 比較により `ja`/`zh`/`ko`/`en` の自動振り分け精度を維持。

### ⑬ 任意追加オプション：日本語対話向け高精度 ASR (`Haas-ja-v1.0-dialogue`)
- **検証結果（v1.0.4 時点）**:
  - `dena-ai` 公開の日本語対話 3 モデル（`nemotron-3.5-asr-streaming-0.6b-ja-dialogue`, `parakeet-tdt_ctc-0.6b-ja-dialogue`, `Haas-ja-v1.0-dialogue`）を精査・実測。
  - **標準は引き続き `ReazonSpeech Zipformer INT8`（70MB / RAM +163MB / RTF ~0.016）を維持**：ポータブル版 ZIP は現在非圧縮ベース約 2.0GB であり GitHub Releases の 2 GiB 上限近傍にあるため、0.6B モデルでの全面置換は行わない。
  - **任意追加オプションとして `Haas-ja-v1.0-dialogue` 量子化 ONNX（約 459MB, Apache-2.0）を採用**：
    - `sherpa-onnx==2.0.1` での実機 A/B テストにて、ロード `1.92s`・RAM `+535MB`・RTF `0.061〜0.063`（約16倍速）、雑音のみ幻聴 `0/4`、句読点・口語・漢字変換の大幅な精度向上を確認。
    - `scripts/download_models.py --with-haas-ja`（GitHub Release アセット `hayamimi-polyglot-ja-haas-dialogue-v1.0-onnx.zip` 優先探索 ➔ Hugging Face ミラーフォールバック）、GUI インストーラー任意チェックボックス、設定画面 `🇯🇵 日本語モデル` ドロップダウン（`config.json` の `asr.ja_model`: `"reazon"` | `"haas_ja_dialogue"`）で切替可能。
    - `ci-release-portable.yml` により、直近リリースに存在する `hayamimi-polyglot-ja-haas-dialogue-v1.0-onnx.zip` を各バージョンリリース（`v1.0.6` 以降）へ自動的に引き継ぎ添付する運用とする。
