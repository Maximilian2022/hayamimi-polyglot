"""
Hayamimi For Business - Local Realtime Multilingual Translation Engine.
Supports multilingual bidirectional translation via SMaLL-100 (330M INT8,
distilled from M2M-100) with legacy M2M-100 fallback, plus FuguMT for Japanese -> English.
Runs offline with no external network requests during runtime.
"""

from __future__ import annotations

import collections
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional

import ctranslate2
import sentencepiece as spm


# Major business language codes supported out-of-the-box (7 Core Languages)
SUPPORTED_LANGUAGES: Dict[str, str] = {
    "ja": "日本語",
    "en": "英語",
    "zh": "中国語 (簡体字)",
    "ko": "韓国語",
    "fr": "フランス語",
    "de": "ドイツ語",
    "es": "スペイン語",
}


class LocalTranslator:
    """
    Local CTranslate2-based multilingual translator for business meetings.
    Supports bidirectional translation across ja, en, zh, ko, fr, de, es.
    """

    def __init__(self, models_dir: Path | str | None = None):
        if models_dir is None:
            candidates = [
                Path(__file__).resolve().parent.parent / "models",
                Path(__file__).resolve().parent.parent.parent / "models",
                Path("models"),
            ]
            for c in candidates:
                if c.is_dir() and ((c / "small100-ct2-int8").is_dir() or (c / "mojicast-m2m100-ct2").is_dir()):
                    models_dir = c
                    break

        self.models_dir = Path(models_dir) if models_dir else Path("models")
        self._queue: collections.deque = collections.deque()
        self._queue_maxlen: int = 4
        self._cond = threading.Condition()
        self._generation: int = 0
        self._is_shutdown = False

        # 1. FuguMT (ja -> en)
        self._fugumt_translator: Optional[ctranslate2.Translator] = None
        self._fugumt_source_sp: Optional[spm.SentencePieceProcessor] = None
        self._fugumt_target_sp: Optional[spm.SentencePieceProcessor] = None

        # 2. SMaLL-100 / M2M-100 (Multilingual bidirectional)
        self._m2m_translator: Optional[ctranslate2.Translator] = None
        self._m2m_sp: Optional[spm.SentencePieceProcessor] = None
        self._multilingual_backend: str = ""

        self._load_models()
        self._worker_thread = threading.Thread(
            target=self._worker_loop, name="TranslatorWorker", daemon=True
        )
        self._worker_thread.start()

    def _load_models(self) -> None:
        """Load CTranslate2 INT8 models if available."""
        # 1. FuguMT (ja -> en)
        fugumt_dir = self.models_dir / "mojicast-fugumt-ja-en-ct2"
        if fugumt_dir.is_dir():
            try:
                self._fugumt_translator = ctranslate2.Translator(
                    str(fugumt_dir),
                    device="cpu",
                    compute_type="int8",
                    inter_threads=1,
                    intra_threads=2,
                )
                source_spm = fugumt_dir / "source.spm"
                target_spm = fugumt_dir / "target.spm"
                if source_spm.is_file() and target_spm.is_file():
                    with open(source_spm, "rb") as f:
                        self._fugumt_source_sp = spm.SentencePieceProcessor(model_proto=f.read())
                    with open(target_spm, "rb") as f:
                        self._fugumt_target_sp = spm.SentencePieceProcessor(model_proto=f.read())
            except Exception as exc:
                print(f"[Translator] Failed to load FuguMT model: {exc}")

        # 2. Multilingual Any-to-Any: prefer SMaLL-100 INT8, fallback to legacy M2M-100
        small100_dir = self.models_dir / "small100-ct2-int8"
        m2m_dir = self.models_dir / "mojicast-m2m100-ct2"
        if small100_dir.is_dir():
            try:
                self._m2m_translator = ctranslate2.Translator(
                    str(small100_dir),
                    device="cpu",
                    compute_type="int8",
                    inter_threads=1,
                    intra_threads=2,
                )
                sp_model = small100_dir / "sentencepiece.bpe.model"
                if not sp_model.is_file():
                    sp_model = small100_dir / "sentencepiece.model"
                if sp_model.is_file():
                    with open(sp_model, "rb") as f:
                        self._m2m_sp = spm.SentencePieceProcessor(model_proto=f.read())
                self._multilingual_backend = "small100"
            except Exception as exc:
                print(f"[Translator] Failed to load SMaLL-100 model: {exc}")
        elif m2m_dir.is_dir():
            try:
                self._m2m_translator = ctranslate2.Translator(
                    str(m2m_dir),
                    device="cpu",
                    compute_type="int8",
                    inter_threads=1,
                    intra_threads=2,
                )
                sp_model = m2m_dir / "sentencepiece.model"
                if sp_model.is_file():
                    with open(sp_model, "rb") as f:
                        self._m2m_sp = spm.SentencePieceProcessor(model_proto=f.read())
                self._multilingual_backend = "m2m100"
            except Exception as exc:
                print(f"[Translator] Failed to load M2M-100 model: {exc}")

    def translate(self, text: str, src_lang: str = "ja", tgt_lang: str = "en") -> str:
        """
        Translate text from src_lang to tgt_lang locally.
        """
        text = text.strip()
        if not text or src_lang == tgt_lang:
            return text

        # Use FuguMT for ja -> en if available (requires trailing </s> EOS token for Marian models)
        if src_lang == "ja" and tgt_lang == "en" and self._fugumt_translator and self._fugumt_source_sp and self._fugumt_target_sp:
            try:
                tokens = self._fugumt_source_sp.encode_as_pieces(text) + ["</s>"]
                results = self._fugumt_translator.translate_batch(
                    [tokens],
                    beam_size=1,
                    no_repeat_ngram_size=3,
                    repetition_penalty=1.1,
                    max_decoding_length=150,
                )
                output_tokens = results[0].hypotheses[0]
                return self._fugumt_target_sp.decode_pieces(output_tokens).strip()
            except Exception:
                pass

        # Universal SMaLL-100 / M2M-100 translation
        if self._m2m_translator and self._m2m_sp:
            try:
                pieces = self._m2m_sp.encode_as_pieces(text)
                if self._multilingual_backend == "small100":
                    tokens = [f"__{tgt_lang}__"] + pieces + ["</s>"]
                    results = self._m2m_translator.translate_batch(
                        [tokens],
                        beam_size=3,
                        no_repeat_ngram_size=3,
                        max_decoding_length=150,
                    )
                else:
                    tokens = [f"__{src_lang}__"] + pieces + ["</s>"]
                    results = self._m2m_translator.translate_batch(
                        [tokens],
                        target_prefix=[[f"__{tgt_lang}__"]],
                        beam_size=1,
                        no_repeat_ngram_size=3,
                        max_decoding_length=150,
                    )
                output_tokens = results[0].hypotheses[0]
                if output_tokens and output_tokens[0] == f"__{tgt_lang}__":
                    output_tokens = output_tokens[1:]
                return self._m2m_sp.decode_pieces(output_tokens).strip()
            except Exception:
                return text

        return text

    def translate_ja_to_en(self, text: str) -> str:
        return self.translate(text, src_lang="ja", tgt_lang="en")

    def translate_en_to_ja(self, text: str) -> str:
        return self.translate(text, src_lang="en", tgt_lang="ja")

    def cancel_pending(self) -> None:
        """Drop all queued translation jobs and invalidate any in-flight job generation (B5)."""
        with self._cond:
            self._generation += 1
            self._queue.clear()
            self._cond.notify_all()

    def _enqueue_job(self, job: tuple) -> None:
        with self._cond:
            if self._is_shutdown:
                return
            while len(self._queue) >= self._queue_maxlen:
                self._queue.popleft()
            self._queue.append(job)
            self._cond.notify()

    def _worker_loop(self) -> None:
        while True:
            with self._cond:
                while not self._queue and not self._is_shutdown:
                    self._cond.wait()
                if self._is_shutdown:
                    return
                job = self._queue.popleft()

            kind = job[0]
            if kind == "single":
                _, gen, text, direction, callback = job
                if gen != self._generation or self._is_shutdown:
                    continue
                if "->" in direction:
                    src, tgt = direction.split("->", 1)
                    res = self.translate(text, src_lang=src.strip(), tgt_lang=tgt.strip())
                else:
                    res = text
                if not self._is_shutdown and gen == self._generation:
                    callback(text, res)
            elif kind == "multicast":
                _, gen, text, src_lang, target_langs, callback = job
                if gen != self._generation or self._is_shutdown:
                    continue
                self._run_multicast_staged(gen, text, src_lang, target_langs, callback)

    def _run_multicast_staged(
        self,
        gen: int,
        text: str,
        src_lang: str,
        target_langs: List[str],
        callback: Callable[[str, Dict[str, str]], None],
    ) -> None:
        """
        Translate ja->en via fast FuguMT first and deliver it immediately without waiting
        for the slower M2M-100 batch across remaining languages (P2).
        """
        clean_text = text.strip()
        targets = [t for t in target_langs if t != src_lang][:5]
        if not clean_text or not targets:
            return

        m2m_targets = list(targets)
        if (
            src_lang == "ja"
            and "en" in targets
            and self._fugumt_translator
            and self._fugumt_source_sp
            and self._fugumt_target_sp
        ):
            try:
                en_trans = self.translate(clean_text, src_lang="ja", tgt_lang="en")
                if en_trans and en_trans != clean_text:
                    if not self._is_shutdown and gen == self._generation:
                        callback(text, {"en": en_trans})
                m2m_targets.remove("en")
            except Exception:
                pass

        if not m2m_targets or self._is_shutdown or gen != self._generation:
            return

        rem_results = self._translate_m2m_batch(clean_text, src_lang, m2m_targets)
        if rem_results and not self._is_shutdown and gen == self._generation:
            callback(text, rem_results)

    def translate_async(
        self,
        text: str,
        direction: str,
        callback: Callable[[str, str], None],
    ) -> None:
        """Asynchronously translate without blocking the audio/ASR pipeline."""
        if not text.strip() or self._is_shutdown:
            return
        with self._cond:
            gen = self._generation
        self._enqueue_job(("single", gen, text, direction, callback))

    def _translate_m2m_batch(self, text: str, src_lang: str, m2m_targets: List[str]) -> Dict[str, str]:
        results: Dict[str, str] = {}
        if not m2m_targets:
            return results
        if self._m2m_translator and self._m2m_sp:
            try:
                pieces = self._m2m_sp.encode_as_pieces(text)
                if self._multilingual_backend == "small100":
                    batch_tokens = [[f"__{tgt}__"] + pieces + ["</s>"] for tgt in m2m_targets]
                    batch_results = self._m2m_translator.translate_batch(
                        batch_tokens,
                        beam_size=3,
                        no_repeat_ngram_size=3,
                        max_decoding_length=150,
                    )
                else:
                    src_tokens = [f"__{src_lang}__"] + pieces + ["</s>"]
                    batch_tokens = [src_tokens] * len(m2m_targets)
                    target_prefixes = [[f"__{tgt}__"] for tgt in m2m_targets]
                    batch_results = self._m2m_translator.translate_batch(
                        batch_tokens,
                        target_prefix=target_prefixes,
                        beam_size=1,
                        no_repeat_ngram_size=3,
                        max_decoding_length=150,
                    )

                for tgt, res_item in zip(m2m_targets, batch_results):
                    if res_item.hypotheses:
                        out_tokens = res_item.hypotheses[0]
                        if out_tokens and out_tokens[0] == f"__{tgt}__":
                            out_tokens = out_tokens[1:]
                        trans_text = self._m2m_sp.decode_pieces(out_tokens).strip()
                        if trans_text and trans_text != text:
                            results[tgt] = trans_text
                return results
            except Exception:
                pass

        for tgt in m2m_targets:
            res = self.translate(text, src_lang=src_lang, tgt_lang=tgt)
            if res and res != text:
                results[tgt] = res
        return results

    def translate_multicast(
        self,
        text: str,
        src_lang: str,
        target_langs: List[str],
    ) -> Dict[str, str]:
        """
        Translate text from src_lang to multiple target languages simultaneously (Max 5 targets).
        """
        text = text.strip()
        if not text:
            return {}

        results: Dict[str, str] = {}
        targets = [t for t in target_langs if t != src_lang][:5]
        if not targets:
            return {}

        # 1. FuguMT for ja -> en if applicable
        m2m_targets = list(targets)
        if src_lang == "ja" and "en" in targets and self._fugumt_translator and self._fugumt_source_sp and self._fugumt_target_sp:
            try:
                en_trans = self.translate(text, src_lang="ja", tgt_lang="en")
                if en_trans and en_trans != text:
                    results["en"] = en_trans
                m2m_targets.remove("en")
            except Exception:
                pass

        # 2. M2M-100 batch inference for all remaining targets
        if m2m_targets:
            results.update(self._translate_m2m_batch(text, src_lang, m2m_targets))

        return results

    def translate_multicast_async(
        self,
        text: str,
        src_lang: str,
        target_langs: List[str],
        callback: Callable[[str, Dict[str, str]], None],
    ) -> None:
        """Asynchronously multicast translate with bounded backlog and staged delivery."""
        if not text.strip() or self._is_shutdown:
            return
        with self._cond:
            gen = self._generation
        self._enqueue_job(("multicast", gen, text, src_lang, list(target_langs), callback))

    def shutdown(self, wait: bool = False) -> None:
        """Cleanly shut down the translation worker thread."""
        with self._cond:
            self._is_shutdown = True
            self._generation += 1
            self._queue.clear()
            self._cond.notify_all()
        if wait and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)
