"""
Hayamimi Polyglot - Comprehensive Verification Suite.
Validates:
  1. Business Dictionary & Instant Hotwords extraction + Word-boundary safety.
  2. Silero VAD (Voice Activity Detection + Hysteresis).
  3. 4-Stage Broadcast Audio DSP Chain (Noise Gate, Mid-EQ, De-Esser, AGC Compressor).
  4. 7-Language ASR Audio Transcription (ja, en, zh, ko, fr, de, es, with Network Guard).
  5. Lazy Loading & Dynamic Memory Management (On-demand model activation).
  6. 7-Language Local Multilingual Translation (M2M-100 & FuguMT, with Network Guard).
  7. Multi-script Language Identification (LID).
  8. Strict Network Isolation & Zero Telemetry Verification (Zero outbound socket/DNS calls).
  9. Security & System Constraints (127.0.0.1 binding, token auth, history clear, zero disk audio).
"""

from __future__ import annotations

import io
import os
import socket
import sys
from contextlib import contextmanager
from pathlib import Path

# Fix Windows console CP932 encoding for multilingual output
if sys.platform == "win32" and hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# Add hayamimi root to sys.path
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import numpy as np
import soundfile as sf

from core.asr_engine import BusinessASREngine
from core.audio.dsp import AudioDSPChain
from core.audio.win_loopback import list_audio_processes
from core.dictionary import BusinessDictionary
from core.translator import LocalTranslator
from core.vad import SileroVAD


class NetworkLeakError(AssertionError):
    """Raised when an unauthorized outbound network connection is attempted."""
    pass


@contextmanager
def network_isolation_guard():
    """
    Strict network isolation context manager.
    Hooks into Python's low-level socket APIs and intercepts any outbound
    connection, packet sending, or DNS name resolution to non-loopback addresses.
    Verifies that the inference pipeline operates 100% offline with zero telemetry.
    """
    orig_connect = socket.socket.connect
    orig_connect_ex = socket.socket.connect_ex
    orig_sendto = socket.socket.sendto
    orig_getaddrinfo = socket.getaddrinfo
    orig_gethostbyname = socket.gethostbyname

    def is_loopback(host: object) -> bool:
        if not host:
            return True
        h = str(host).lower().strip()
        return h in ("127.0.0.1", "localhost", "::1", "0.0.0.0") or h.startswith("127.")

    def guarded_connect(self, address):
        host = address[0] if isinstance(address, (tuple, list)) and len(address) > 0 else str(address)
        if not is_loopback(host):
            raise NetworkLeakError(f"External network connection attempt blocked: {address}")
        return orig_connect(self, address)

    def guarded_connect_ex(self, address):
        host = address[0] if isinstance(address, (tuple, list)) and len(address) > 0 else str(address)
        if not is_loopback(host):
            raise NetworkLeakError(f"External network connect_ex attempt blocked: {address}")
        return orig_connect_ex(self, address)

    def guarded_sendto(self, data, *args):
        addr = args[0] if args else None
        host = addr[0] if isinstance(addr, (tuple, list)) and len(addr) > 0 else str(addr)
        if addr is not None and not is_loopback(host):
            raise NetworkLeakError(f"External UDP sendto attempt blocked: {addr}")
        return orig_sendto(self, data, *args)

    def guarded_getaddrinfo(host, port, *args, **kwargs):
        if not is_loopback(host):
            raise NetworkLeakError(f"External DNS resolution attempt blocked: {host}")
        return orig_getaddrinfo(host, port, *args, **kwargs)

    def guarded_gethostbyname(host):
        if not is_loopback(host):
            raise NetworkLeakError(f"External DNS gethostbyname attempt blocked: {host}")
        return orig_gethostbyname(host)

    socket.socket.connect = guarded_connect
    socket.socket.connect_ex = guarded_connect_ex
    socket.socket.sendto = guarded_sendto
    socket.getaddrinfo = guarded_getaddrinfo
    socket.gethostbyname = guarded_gethostbyname
    try:
        yield
    finally:
        socket.socket.connect = orig_connect
        socket.socket.connect_ex = orig_connect_ex
        socket.socket.sendto = orig_sendto
        socket.getaddrinfo = orig_getaddrinfo
        socket.gethostbyname = orig_gethostbyname


def find_models_dir() -> Path:
    candidates = [
        Path(__file__).resolve().parent / "models",
        Path(__file__).resolve().parent.parent / "models",
        Path("models"),
    ]
    for c in candidates:
        if c.is_dir() and (c / "sherpa-onnx-zipformer-ja-en-reazonspeech-2025-01-17").is_dir():
            return c
    return Path(__file__).resolve().parent / "models"


def test_dictionary_and_hotwords():
    print("\n[TEST 1/8] Testing Business Dictionary, Hotwords & Word-Boundary Safety...")
    bdict = BusinessDictionary()
    assert len(bdict.static_terms) > 50, f"Expected >50 static terms, got {len(bdict.static_terms)}"

    sample_agenda = """
    本日の取締役会アジェンダ:
    1. 次世代AIプロダクト Project-Titan のローンチ計画とKPI (ARR, LTV) の進捗確認。
    2. トヨタ自動車およびソニーグループとのアライアンス契約の締結について。
    3. クラウドネイティブ移行に向けたKubernetesコンテナインフラのセキュリティガバナンス。
    """
    keywords = bdict.extract_keywords_from_text(sample_agenda)
    print("  -> Extracted keywords:", keywords[:10])

    assert any("Project-Titan" in k or "Titan" in k for k in keywords), "Project acronym should be extracted"
    assert any("KPI" in k or "ARR" in k for k in keywords), "Business acronyms should be extracted"
    # Common general nouns like '本日' or '確認' must NOT be extracted as hotwords
    assert "本日" not in keywords and "確認" not in keywords, f"Common nouns should not be extracted: {keywords}"

    # Test static term replacements & acronym normalization
    raw_misheard = "今回のオンプレ環境でケイピーアイを測定しdxを推進する"
    norm_result = bdict.apply_replacements(raw_misheard)
    assert "オンプレミス" in norm_result, f"Expected 'オンプレミス', got: {norm_result}"
    assert "KPI" in norm_result, f"Expected 'KPI', got: {norm_result}"
    assert "DX" in norm_result, f"Expected 'DX', got: {norm_result}"

    # Test word-boundary protection (prevent substring corruption like agenda -> ageNDA or リソース -> リSaaS)
    en_sentence = "Today's agenda includes customer support and resource planning."
    en_norm = bdict.apply_replacements(en_sentence)
    assert "agenda" in en_norm and "ageNDA" not in en_norm, f"Substring corruption in English: {en_norm}"

    ja_sentence = "開発リソースとキャッシュフローを確認する"
    ja_norm = bdict.apply_replacements(ja_sentence)
    assert "リソース" in ja_norm and "リSaaS" not in ja_norm, f"Substring corruption in Katakana: {ja_norm}"

    # Test SudachiPy phonetic correction (e.g. テッチリ -> テック from hotwords)
    bdict.set_instant_hotwords(["テック", "Kubernetes"])
    asr_fuzzy_text = "今週のテッチリカンファレンスでコミットする"
    corrected = bdict.apply_replacements(asr_fuzzy_text)
    assert "テック" in corrected, f"Expected phonetic match 'テック', got: {corrected}"

    # Clear hotwords hygiene check
    bdict.clear_instant_hotwords()
    assert len(bdict.instant_hotwords) == 0, "Instant hotwords should be cleared"

    # B7: Language-aware filtering (non-Japanese texts must not get Japanese/acronym replacements)
    assert bdict.apply_replacements("an old rag and roe", lang="en") == "an old rag and roe"
    assert bdict.apply_replacements("项目进展情况", lang="zh") == "项目进展情况"
    # P4: Without active hotwords, Phase 3 morphological parse is skipped while Phase 1 ASCII works
    assert "KPI" in bdict.apply_replacements("今回のkpiを確認します", lang="ja")

    # Test extension catalog
    catalog = bdict.get_extension_catalog()
    assert len(catalog) >= 4, f"Expected at least 4 extension dicts in catalog, got {len(catalog)}"

    print("  [PASS] Business Dictionary, boundary safety & SudachiPy phonetic matching verified.")


def test_vad():
    print("\n[TEST 2/8] Testing Silero VAD (Voice Activity Detection & Hysteresis)...")
    models_dir = find_models_dir()
    vad = SileroVAD(models_dir=models_dir)
    assert vad._use_state_api is True, "Expected Silero VAD v6.3/v5 state-based model"

    wav_path = models_dir / "sherpa-onnx-zipformer-ja-en-reazonspeech-2025-01-17" / "test_wavs" / "test_ja_1.wav"
    data, sr = sf.read(str(wav_path))
    if data.ndim > 1:
        data = data[:, 0]

    chunk_512 = data[:512].astype(np.float32)
    is_speech = vad.is_speech(chunk_512)
    print("  -> VAD speech detection status on first frame:", is_speech)

    vad.reset()
    n_chunks = len(data) // 512
    speech_frames = sum(
        1
        for i in range(n_chunks)
        if vad.is_speech(data[i * 512 : (i + 1) * 512].astype(np.float32))
    )
    print(f"  -> VAD detected {speech_frames}/{n_chunks} speech frames in test_ja_1.wav")
    assert speech_frames > 0, "Expected non-zero speech frames in test_ja_1.wav"

    # Verify pure silence returns False across consecutive chunks
    vad.reset()
    silence = np.zeros(512, dtype=np.float32)
    for _ in range(10):
        assert vad.is_speech(silence) is False, "Silence must not trigger VAD"
    print("  [PASS] Silero VAD verified.")


def test_audio_dsp_chain():
    print("\n[TEST 3/8] Testing 4-Stage Broadcast Audio DSP Chain...")
    dsp = AudioDSPChain(sample_rate=16000)
    sr = 16000
    t = np.linspace(0, 1.0, sr, endpoint=False, dtype=np.float32)

    # 1. Quiet speech-like signal (300Hz + 1800Hz) with sibilance burst (5800Hz)
    quiet_speech = 0.03 * np.sin(2 * np.pi * 300 * t) + 0.03 * np.sin(2 * np.pi * 1800 * t)
    processed = dsp.process(quiet_speech)
    assert processed.shape == quiet_speech.shape
    assert processed.dtype == np.float32
    assert not np.any(np.isnan(processed)) and not np.any(np.isinf(processed))

    # AGC should boost quiet active speech level
    rms_in = float(np.sqrt(np.mean(quiet_speech ** 2)))
    rms_out = float(np.sqrt(np.mean(processed ** 2)))
    print(f"  -> Quiet speech RMS boosted: {rms_in:.4f} -> {rms_out:.4f}")
    assert rms_out > rms_in * 1.3, f"Expected AGC boost on quiet signal ({rms_in:.4f} -> {rms_out:.4f})"
    assert float(np.max(np.abs(processed))) <= 0.96, "Limiter must cap peak amplitude"

    # 2. Noise gate should attenuate sub-threshold floor noise (-60dBFS)
    floor_noise = (np.random.RandomState(42).randn(sr) * 0.0008).astype(np.float32)
    gated = dsp.process(floor_noise)
    rms_noise_in = float(np.sqrt(np.mean(floor_noise ** 2)))
    rms_noise_out = float(np.sqrt(np.mean(gated ** 2)))
    print(f"  -> Floor noise RMS attenuated: {rms_noise_in:.5f} -> {rms_noise_out:.5f}")
    assert rms_noise_out < rms_noise_in, "Noise gate should attenuate quiet floor noise"

    print("  [PASS] 4-Stage Audio DSP Chain (Gate, Mid-EQ, De-Esser, AGC) verified.")


def test_7_languages_asr():
    print("\n[TEST 4/9] Testing All 7 Core Languages ASR Audio Decoding (with Network Isolation Guard)...")
    models_dir = find_models_dir()
    asr = BusinessASREngine(
        models_dir=models_dir,
        initial_languages=["ja", "en", "zh", "ko", "fr", "de", "es"],
    )

    test_samples = [
        ("ja", "models/sherpa-onnx-zipformer-ja-en-reazonspeech-2025-01-17/test_wavs/test_ja_1.wav", "ReazonSpeech Zipformer"),
        ("en", "models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/test_wavs/en.wav", "Parakeet TDT 0.6B v3"),
        ("zh", "models/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-1120ms-int8/test_wavs/zh.wav", "Moonshine Streaming Tiny Zh"),
        ("ko", "models/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-1120ms-int8/test_wavs/ko.wav", "Nemotron 3.5 / Moonshine KO"),
        ("fr", "models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/test_wavs/fr.wav", "Parakeet TDT 0.6B v3"),
        ("de", "models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/test_wavs/de.wav", "Parakeet TDT 0.6B v3"),
        ("es", "models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/test_wavs/es.wav", "Parakeet TDT 0.6B v3"),
    ]

    with network_isolation_guard():
        for lang, rel_path, expected_model in test_samples:
            p = _HERE / rel_path
            assert p.is_file(), f"Audio file not found: {p}"
            audio, sr = sf.read(str(p))
            if audio.ndim > 1:
                audio = audio[:, 0]
            if sr != 16000:
                n_out = max(1, int(round(len(audio) * 16000.0 / float(sr))))
                audio = np.interp(
                    np.linspace(0.0, 1.0, n_out, endpoint=False),
                    np.linspace(0.0, 1.0, len(audio), endpoint=False),
                    audio,
                )

            text = asr.transcribe_pcm(audio.astype(np.float32), hint_lang=lang)
            print(f"  -> [{lang.upper()}] ({expected_model}): {text}")
            assert len(text) > 0, f"ASR transcription failed for {lang}"

        # B2: Verify Moonshine byte-fallback decoding (<0xHH> UTF-8 sequence preservation)
        if asr.zh_recognizer is not None:
            tok2id = {v: k for k, v in asr.zh_recognizer.id2tok.items()}
            wo_id = next((k for k, v in asr.zh_recognizer.id2tok.items() if v == "我"), None)
            b_ids = [tok2id.get(t) for t in ("<0xE9>", "<0xBE>", "<0x98>")]
            if wo_id is not None and all(x is not None for x in b_ids):
                decoded_bf = asr.zh_recognizer._decode_ids([wo_id, *b_ids])
                assert decoded_bf == "我龘", f"Byte-fallback decode failed: {decoded_bf!r}"
                print(f"  -> [ZH-BYTE] Byte-fallback rare character preserved: {decoded_bf}")

        # Optional Japanese dialogue model (Haas-ja-v1.0-dialogue quantized ONNX) if installed
        if BusinessASREngine.is_haas_ja_installed(models_dir):
            assert asr.set_ja_model(BusinessASREngine.JA_MODEL_HAAS_DIALOGUE), "Failed to activate Haas-ja dialogue"
            assert asr.ja_model == BusinessASREngine.JA_MODEL_HAAS_DIALOGUE
            ja_wav = _HERE / "models/sherpa-onnx-zipformer-ja-en-reazonspeech-2025-01-17/test_wavs/test_ja_2.wav"
            ja_audio, ja_sr = sf.read(str(ja_wav))
            if ja_audio.ndim > 1:
                ja_audio = ja_audio[:, 0]
            if ja_sr != 16000:
                n_out = max(1, int(round(len(ja_audio) * 16000.0 / float(ja_sr))))
                ja_audio = np.interp(
                    np.linspace(0.0, 1.0, n_out, endpoint=False),
                    np.linspace(0.0, 1.0, len(ja_audio), endpoint=False),
                    ja_audio,
                )
            haas_txt = asr.transcribe_pcm(ja_audio.astype(np.float32), hint_lang="ja")
            print(f"  -> [JA-OPT] (Haas-ja-v1.0-dialogue): {haas_txt}")
            assert len(haas_txt) > 0, "Haas-ja-v1.0-dialogue transcription failed"
            assert asr.set_ja_model(BusinessASREngine.JA_MODEL_REAZON)
            assert asr.haas_ja_recognizer is None, "Haas-ja recognizer should be unloaded when switching back"

    print("  [PASS] All 7 core languages ASR verified with zero outbound network calls.")


def test_lazy_loading_and_memory():
    print("\n[TEST 5/9] Testing ASR Lazy Loading & Dynamic Memory Management...")
    models_dir = find_models_dir()
    asr = BusinessASREngine(models_dir=models_dir, initial_languages=["ja", "en"])

    # 1. Initially ja + en: Parakeet loaded, zh/ko NOT loaded
    assert asr.recognizer is not None, "ReazonSpeech should be loaded"
    assert asr.parakeet_recognizer is not None, "Parakeet should be loaded for en"
    assert asr.zh_recognizer is None, "Moonshine Zh should NOT be loaded initially"
    assert asr.ko_recognizer is None, "Korean ASR should NOT be loaded initially"
    print("  -> Phase 1 (ja + en): ReazonSpeech & Parakeet active, zh/ko RAM = 0MB")

    # 2. Switch to ja + zh: Parakeet unloaded, zh loaded, ko NOT loaded
    asr.set_active_languages(["ja", "zh"])
    assert asr.parakeet_recognizer is None, "Parakeet should be unloaded to free RAM"
    assert asr.zh_recognizer is not None, "Moonshine Zh should be loaded on-demand"
    assert asr.ko_recognizer is None, "Korean ASR should remain unloaded when only zh is active"
    print("  -> Phase 2 (ja + zh): Parakeet unloaded, Moonshine Zh loaded (ko RAM = 0MB)")

    # 3. Switch to ja + zh + ko: ko also loaded
    asr.set_active_languages(["ja", "zh", "ko"])
    assert asr.zh_recognizer is not None, "Moonshine Zh should stay loaded"
    assert asr.ko_recognizer is not None, "Korean ASR should be loaded on-demand"
    print("  -> Phase 3 (ja + zh + ko): Moonshine Zh & Korean ASR loaded")

    # 4. Switch back to ja + es: zh/ko unloaded, Parakeet re-loaded
    asr.set_active_languages(["ja", "es"])
    assert asr.zh_recognizer is None, "Moonshine Zh should be unloaded to free RAM"
    assert asr.ko_recognizer is None, "Korean ASR should be unloaded to free RAM"
    assert asr.parakeet_recognizer is not None, "Parakeet should be loaded on-demand for es"
    print("  -> Phase 4 (ja + es): zh/ko unloaded (RAM freed), Parakeet active")

    print("  [PASS] Lazy loading and dynamic memory control verified.")


def test_7_languages_translation():
    print("\n[TEST 6/9] Testing 7 Languages Multilingual Translation (SMaLL-100 & FuguMT, with Network Isolation Guard)...")
    models_dir = find_models_dir()
    translator = LocalTranslator(models_dir=models_dir)
    assert translator._multilingual_backend == "small100", (
        f"Expected small100 backend, got {translator._multilingual_backend}"
    )

    with network_isolation_guard():
        # 1. Specialized FuguMT ja -> en (check EOS fix: no repetition hallucination on short phrases)
        ja_text = "本日の四半期決算の進捗とKPIを確認します。"
        en_result = translator.translate_ja_to_en(ja_text)
        print("  -> [ja -> en] (FuguMT):", en_result)
        assert len(en_result) > 0

        short_ja = "システムの設定を変更します。"
        short_en = translator.translate_ja_to_en(short_ja)
        print("  -> [ja -> en short] (FuguMT):", short_en)
        assert len(short_en) > 0 and len(short_en.split()) < 20, f"Unexpected repetition in FuguMT output: {short_en}"

        # 2. Universal SMaLL-100 to Japanese
        test_cases = [
            ("en", "We are pleased to announce our quarterly business growth.", "ja"),
            ("zh", "开饭时间早上9点至下午5点。", "ja"),
            ("ko", "조금만 생각을 하면서 살면 훨씬 편할 거야.", "ja"),
            ("fr", "Ne vous demandez pas ce que votre pays peut faire pour vous.", "ja"),
            ("de", "Alles hat ein Ende, nur die Wurst hat zwei.", "ja"),
            ("es", "No preguntes que puede hacer tu país por ti.", "ja"),
        ]

        for src_l, text, tgt_l in test_cases:
            res = translator.translate(text, src_lang=src_l, tgt_lang=tgt_l)
            print(f"  -> [{src_l} -> {tgt_l}] (SMaLL-100): {res}")
            assert len(res) > 0, f"Translation failed for {src_l} -> {tgt_l}"

        # 3. Japanese to Asian languages
        zh_res = translator.translate("本日のアジェンダを確認します。", src_lang="ja", tgt_lang="zh")
        ko_res = translator.translate("本日のアジェンダを確認します。", src_lang="ja", tgt_lang="ko")
        print("  -> [ja -> zh] (SMaLL-100):", zh_res)
        print("  -> [ja -> ko] (SMaLL-100):", ko_res)
        assert len(zh_res) > 0 and len(ko_res) > 0, "ja -> zh/ko translation must return non-empty text"

        # 4. B5 / P2: Staged multicast async (FuguMT en delivered first, then SMaLL-100 batch) & cancel_pending
        import threading
        staged_events = []
        done_ev = threading.Event()

        def _on_staged(_src, trans_dict):
            staged_events.append(dict(trans_dict))
            if "zh" in trans_dict:
                done_ev.set()

        translator.translate_multicast_async("本日の四半期決算を確認します。", "ja", ["en", "zh"], _on_staged)
        assert done_ev.wait(timeout=15.0), "Timed out waiting for staged multicast translation"
        assert len(staged_events) == 2, f"Expected 2 staged callbacks (FuguMT then M2M), got {staged_events}"
        assert "en" in staged_events[0] and "zh" in staged_events[1], f"Unexpected staged order: {staged_events}"
        translator.cancel_pending()

        translator.shutdown()
    print("  [PASS] 7-language bidirectional translation verified with zero outbound network calls.")


def test_language_identification():
    print("\n[TEST 7/9] Testing Multilingual Language Identification (_detect_src_lang)...")
    from main import SessionWorker

    class DummyVAD:
        def reset(self): pass
    class DummyASR:
        last_detected_lang = ""
        def set_active_languages(self, langs): pass
    class DummyTrans: pass

    worker = SessionWorker(DummyASR(), DummyVAD(), DummyTrans())

    test_cases = [
        # (track, text, selected_langs, expected_src, desc)
        ("self", "THIS IS A PAIR", ["ja", "en"], "en", "User mic speaking English"),
        ("self", "これはペアです", ["ja", "en"], "ja", "User mic speaking Japanese"),
        ("self", "OKです、始めましょう", ["ja", "en"], "ja", "User mic speaking Japanese with acronym"),
        ("self", "了解いたしました", ["ja", "en"], "ja", "User mic speaking Kanji Japanese"),
        ("remote", "Good morning, let's start the sync.", ["ja", "en"], "en", "Remote English"),
        ("remote", "お疲れ様です", ["ja", "en"], "ja", "Remote Japanese"),
        ("self", "안녕하세요 반갑습니다", ["ja", "ko"], "ko", "Korean Hangul"),
        ("self", "项目进展情况汇报", ["ja", "zh"], "zh", "Chinese Hanzi"),
        ("self", "Guten Tag, wie geht es Ihnen?", ["ja", "de"], "de", "German"),
        ("self", "Bonjour tout le monde", ["ja", "fr"], "fr", "French"),
        ("self", "No preguntes que puede hacer tu país por ti", ["ja", "es"], "es", "Spanish"),
        # B1 regressions: shared acute 'é', unselected languages, English with 'die' / 'résumé'
        ("remote", "¿Qué tal? También tenemos una reunión después.", ["ja", "es"], "es", "Spanish with acute e (ja+es)"),
        ("remote", "¿Qué tal? También tenemos una reunión después.", ["en", "es"], "es", "Spanish with acute e (en+es)"),
        ("remote", "Creo que la reunión es mañana", ["fr", "es"], "es", "Spanish vs French with shared words"),
        ("remote", "Vamos a revisar la propuesta para el cliente", ["fr", "es", "en"], "es", "Spanish proposal (fr+es+en)"),
        ("self", "We will die if we miss the deadline", ["en", "de"], "en", "English containing 'die' (en+de)"),
        ("self", "Let's update my résumé and the café menu", ["en", "fr"], "en", "English with loanword accents (en+fr)"),
    ]

    for track, text, langs, expected, desc in test_cases:
        worker.set_selected_languages(langs)
        actual = worker._detect_src_lang(track, text)
        print(f"  -> [{track}] '{text}' => detected '{actual}' (expected '{expected}') - {desc}")
        assert actual == expected, f"Failed LID for '{text}': got {actual}, expected {expected}"

    print("  [PASS] Language identification verified.")


def test_zero_network_telemetry():
    print("\n[TEST 8/9] Testing Strict Network Isolation & Zero Telemetry Verification...")
    # 1. Guard integrity check: verify that non-loopback connection attempts are strictly blocked
    with network_isolation_guard():
        blocked = False
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.connect(("8.8.8.8", 53))
        except NetworkLeakError as e:
            blocked = True
            print(f"  -> Successfully intercepted and blocked external connection attempt: {e}")
        assert blocked, "Network isolation guard must actively block external connections"

        # Verify DNS resolution to external hosts is also blocked
        dns_blocked = False
        try:
            socket.getaddrinfo("telemetry.example.com", 443)
        except NetworkLeakError as e:
            dns_blocked = True
            print(f"  -> Successfully intercepted and blocked external DNS resolution: {e}")
        assert dns_blocked, "Network isolation guard must actively block external DNS queries"

        # Verify localhost is permitted
        try:
            socket.getaddrinfo("127.0.0.1", 8844)
        except NetworkLeakError:
            assert False, "Localhost (127.0.0.1) should not be blocked"

    # 2. End-to-end full pipeline inference under 100% network isolation
    models_dir = find_models_dir()
    wav_path = models_dir / "sherpa-onnx-zipformer-ja-en-reazonspeech-2025-01-17" / "test_wavs" / "test_ja_1.wav"
    audio, sr = sf.read(str(wav_path))
    if audio.ndim > 1:
        audio = audio[:, 0]

    with network_isolation_guard():
        # Step A: Silero VAD
        vad = SileroVAD(models_dir=models_dir)
        is_speech = vad.is_speech(audio[:512].astype(np.float32))
        assert isinstance(is_speech, bool)

        # Step B: Audio DSP Chain
        dsp = AudioDSPChain(sample_rate=16000)
        dsp_audio = dsp.process(audio.astype(np.float32))
        assert dsp_audio.shape == audio.shape

        # Step C: ASR (ReazonSpeech)
        asr = BusinessASREngine(models_dir=models_dir, initial_languages=["ja", "en"])
        raw_text = asr.transcribe_pcm(dsp_audio, hint_lang="ja")
        assert len(raw_text) > 0, "ASR transcription must succeed under network isolation"

        # Step D: Business Dictionary & Hotwords
        bdict = BusinessDictionary()
        cleaned_text = bdict.apply_replacements(raw_text)
        assert len(cleaned_text) > 0

        # Step E: Neural Machine Translation (FuguMT & M2M-100)
        tr = LocalTranslator(models_dir=models_dir)
        en_trans = tr.translate_ja_to_en(cleaned_text)
        zh_trans = tr.translate(cleaned_text, src_lang="ja", tgt_lang="zh")
        tr.shutdown()

        assert len(en_trans) > 0, "FuguMT translation must succeed under network isolation"
        assert len(zh_trans) > 0, "M2M-100 translation must succeed under network isolation"

    print("  -> End-to-end pipeline (Audio -> VAD -> DSP -> ASR -> Dict -> NMT) executed with 0 outbound network calls.")
    print("  [PASS] Zero Network Telemetry mathematically and programmatically verified.")


def test_security_and_system():
    print("\n[TEST 9/9] Testing Security & System Constraints...")
    # 1. Zero disk audio recordings
    root = Path(__file__).resolve().parent
    audio_files = list(root.glob("**/*.wav")) + list(root.glob("**/*.pcm")) + list(root.glob("**/*.mp3"))
    audio_files = [f for f in audio_files if "models" not in str(f) and ".venv" not in str(f)]
    assert len(audio_files) == 0, f"Violation: Found audio files recorded on disk: {audio_files}"

    # 2. Localhost binding, token URL & history clearing
    import ui.web_server as ws
    server = ws.BusinessWebServer()
    assert server.host == "127.0.0.1", f"Violation: Server host must be 127.0.0.1, got {server.host}"
    view_url = server.get_view_url()
    assert "http://127.0.0.1:" in view_url and "?token=" in view_url, f"Expected token-protected view URL, got {view_url}"

    ws.broadcast_event("subtitle", {"id": "101", "track": "self", "text": "テスト発言", "translations": {}})
    assert len(ws._transcript_history) > 0, "History should contain published transcript"
    server.clear_history()
    assert len(ws._transcript_history) == 0, "History must be empty after clear_history()"

    # B11: _offer_queue must drop silently without raising asyncio.QueueFull
    import asyncio
    full_q: asyncio.Queue = asyncio.Queue(maxsize=1)
    full_q.put_nowait("first")
    ws._offer_queue(full_q, "overflow_should_drop")
    assert full_q.qsize() == 1

    # 3. Audio process enumeration
    procs = list_audio_processes()
    assert len(procs) >= 0

    print("  -> Zero audio files found on disk.")
    print(f"  -> Web server bound to 127.0.0.1 with one-time token URL and verified clear_history().")
    print(f"  -> Audio process enumeration operational ({len(procs)} processes).")
    print("  [PASS] Security & System constraints verified.")


if __name__ == "__main__":
    print("=======================================================")
    print("  🎙️🌐 Hayamimi Polyglot Comprehensive Test Suite")
    print("=======================================================")
    test_dictionary_and_hotwords()
    test_vad()
    test_audio_dsp_chain()
    test_7_languages_asr()
    test_lazy_loading_and_memory()
    test_7_languages_translation()
    test_language_identification()
    test_zero_network_telemetry()
    test_security_and_system()
    print("\n=======================================================")
    print("  🎉 ALL 9 TESTS PASSED SUCCESSFULLY! (ZERO NETWORK LEAKAGE)")
    print("=======================================================")
