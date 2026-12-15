"""
Hayamimi For Business - Silero VAD (ONNX).
Runs offline with CPU-optimized inference.
"""

from __future__ import annotations

from pathlib import Path
import numpy as np
import onnxruntime as ort


class SileroVAD:
    """Silero VAD ONNX wrapper for real-time speech detection with hysteresis."""

    def __init__(self, model_path: Path | str | None = None, models_dir: Path | str | None = None, threshold: float = 0.45):
        if model_path is not None:
            mp = Path(model_path)
            if mp.is_dir():
                models_dir = mp
                model_path = None

        if model_path is None:
            if models_dir:
                p = Path(models_dir) / "silero_vad.onnx"
                if p.is_file():
                    model_path = p
            if model_path is None:
                candidates = [
                    Path(__file__).resolve().parent.parent / "models" / "silero_vad.onnx",
                    Path("models") / "silero_vad.onnx",
                    Path.home() / ".cache" / "hayamimi-polyglot" / "models" / "silero_vad.onnx",
                ]
                for c in candidates:
                    if c.is_file():
                        model_path = c
                        break

        if model_path is None or not Path(model_path).is_file():
            raise FileNotFoundError(f"Silero VAD model not found: {model_path}")

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        self.session = ort.InferenceSession(str(model_path), opts, providers=["CPUExecutionProvider"])
        self.threshold = threshold
        self._neg_threshold = max(0.20, threshold - 0.15)
        self._triggered = False

        # Auto-detect input names/shapes (Silero v4 uses 'x' + 'h'/'c', v5/v6 uses 'input' + 'state' + 64-sample context)
        self._input_meta = {inp.name: inp for inp in self.session.get_inputs()}
        self._audio_input_name = "x" if "x" in self._input_meta else "input"
        self._needs_sr = "sr" in self._input_meta
        self._use_state_api = "state" in self._input_meta
        self._sr_is_scalar = bool(self._needs_sr and not self._input_meta["sr"].shape)
        self.reset()

    def reset(self):
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, 64), dtype=np.float32)
        self._h = np.zeros((2, 1, 64), dtype=np.float32)
        self._c = np.zeros((2, 1, 64), dtype=np.float32)
        self._triggered = False

    def is_speech(self, chunk_512: np.ndarray, sample_rate: int = 16000) -> bool:
        """Process a 512-sample float32 chunk (32ms at 16kHz) using Silero VAD probabilities."""
        if len(chunk_512) != 512:
            return False

        try:
            if self._use_state_api:
                x_chunk = chunk_512.reshape(1, 512).astype(np.float32)
                x = np.concatenate([self._context, x_chunk], axis=1)
                self._context = x[:, -64:]
                inputs = {
                    self._audio_input_name: x,
                    "state": self._state,
                }
            else:
                x = chunk_512.reshape(1, -1).astype(np.float32)
                inputs = {
                    self._audio_input_name: x,
                    "h": self._h,
                    "c": self._c,
                }

            if self._needs_sr:
                inputs["sr"] = (
                    np.array(sample_rate, dtype=np.int64)
                    if self._sr_is_scalar
                    else np.array([sample_rate], dtype=np.int64)
                )

            outputs = self.session.run(None, inputs)
            out = outputs[0]
            if self._use_state_api:
                if len(outputs) > 1:
                    self._state = outputs[1]
            else:
                self._h, self._c = outputs[1], outputs[2]

            prob = float(out.flatten()[0])
            if prob >= self.threshold:
                self._triggered = True
                return True
            if self._triggered and prob >= self._neg_threshold:
                return True
            self._triggered = False
            return False
        except Exception:
            rms = float(np.sqrt(np.mean(chunk_512**2)))
            return rms > 0.03
