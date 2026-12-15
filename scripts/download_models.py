"""
Hayamimi Polyglot - Automated Model Downloader for CI & Clean Setup.
Downloads official open-source INT8 models directly from GitHub releases & Hugging Face.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODELS_DIR = ROOT / "models"
GITHUB_REPO = "Maximilian2022/hayamimi-polyglot"

SILERO_VAD_URL = (
    "https://raw.githubusercontent.com/snakers4/silero-vad/v6.3/src/silero_vad/data/silero_vad_16k_op15.onnx"
)
SILERO_VAD_MIN_BYTES = 1_000_000

SMALL100_REPO = "https://huggingface.co/solavr/small100-ctranslate2-int8/resolve/main/"
SMALL100_FILES = [
    "LICENSE",
    "NOTICE",
    "config.json",
    "model.bin",
    "sentencepiece.bpe.model",
    "shared_vocabulary.json",
]

HAAS_JA_DIRNAME = "haas-ja-v1.0-dialogue-onnx-quantized"
HAAS_JA_GITHUB_ASSET = "hayamimi-polyglot-ja-haas-dialogue-v1.0-onnx.zip"
HAAS_JA_HF_REPO = "https://huggingface.co/mikasa0231/Haas-ja-v1.0-dialogue-onnx-quantized/resolve/main/"
HAAS_JA_REQUIRED_FILES = [
    "tokens.txt",
    "encoder.quantized.onnx",
    "encoder.data",
    "decoder.onnx",
    "joiner.onnx",
]
HAAS_JA_FILES = ["LICENSE", "NOTICE", *HAAS_JA_REQUIRED_FILES]

MOONSHINE_ZH_REPO = "https://huggingface.co/Masterx/moonshine-streaming-tiny-zh-ONNX/resolve/main/"
MOONSHINE_ZH_FILES = [
    "LICENSE",
    "README.md",
    "config.json",
    "generation_config.json",
    "preprocessor_config.json",
    "processor_config.json",
    "special_tokens_map.json",
    "streaming_config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "frontend.onnx",
    "encoder_int8.onnx",
    "adapter_int8.onnx",
    "cross_kv_int8.onnx",
    "decoder_kv_int8.onnx",
]

NEMOTRON_REPO = (
    "https://huggingface.co/csukuangfj2/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-1120ms-int8-2026-06-11/resolve/main/"
)
NEMOTRON_FILES = [
    "README.md",
    "tokens.txt",
    "encoder.int8.onnx",
    "decoder.int8.onnx",
    "joiner.int8.onnx",
    "test_wavs/zh.wav",
    "test_wavs/ko.wav",
    "test_wavs/ja.wav",
    "test_wavs/en.wav",
]


def download_file(url: str, dst: Path, desc: str = "") -> None:
    if dst.exists() and dst.stat().st_size > 0:
        print(f"  [Cached] {dst.name} ({dst.stat().st_size / (1024*1024):.1f} MB)")
        return
    print(f"[Downloading] {desc or dst.name} from {url} ...")
    dst.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Hayamimi-Model-Downloader"})
    temp_dst = dst.with_suffix(dst.suffix + ".tmp")
    with urllib.request.urlopen(req, timeout=120) as resp, open(temp_dst, "wb") as out:
        shutil.copyfileobj(resp, out)
    temp_dst.replace(dst)
    print(f"  [OK] Saved to {dst.name} ({dst.stat().st_size / (1024*1024):.1f} MB)")


def extract_tar_bz2(tar_path: Path, dst_dir: Path) -> None:
    print(f"[Extracting] {tar_path.name} to {dst_dir} ...")
    with tarfile.open(tar_path, "r:bz2") as tar:
        try:
            tar.extractall(path=dst_dir, filter="data")
        except TypeError:
            tar.extractall(path=dst_dir)
    print(f"  [OK] Extracted {tar_path.name}")


def _is_haas_ja_complete(haas_dir: Path) -> bool:
    return haas_dir.is_dir() and all(
        (haas_dir / fn).is_file() and (haas_dir / fn).stat().st_size > 0
        for fn in HAAS_JA_REQUIRED_FILES
    )


def _find_github_release_asset(asset_name: str) -> str | None:
    """Look up browser_download_url for a named asset across recent GitHub releases."""
    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=10"
    req = urllib.request.Request(
        api_url,
        headers={"User-Agent": "Hayamimi-Model-Downloader", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            releases = json.loads(resp.read().decode("utf-8"))
        for rel in releases:
            for asset in rel.get("assets", []):
                if asset.get("name") == asset_name and asset.get("browser_download_url"):
                    return str(asset["browser_download_url"])
    except Exception as exc:
        print(f"  [Info] GitHub Releases lookup skipped ({exc}); using Hugging Face mirror.")
    return None


def _extract_haas_zip_safely(zip_path: Path, haas_dir: Path) -> None:
    """Extract Haas-ja archive into haas_dir with zip-slip path traversal protection."""
    haas_dir.mkdir(parents=True, exist_ok=True)
    haas_resolved = haas_dir.resolve()
    allowed = set(HAAS_JA_FILES)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            raw_name = info.filename.replace("\\", "/")
            parts = [p for p in raw_name.split("/") if p]
            if not parts or any(p in (".", "..") or ":" in p for p in parts):
                raise RuntimeError(f"Unsafe ZIP entry path rejected: {info.filename}")
            base_name = parts[-1]
            if base_name not in allowed:
                continue
            target = (haas_dir / base_name).resolve()
            target.relative_to(haas_resolved)  # raises ValueError on traversal
            tmp_target = target.with_suffix(target.suffix + ".tmp")
            with zf.open(info, "r") as src_f, open(tmp_target, "wb") as out_f:
                shutil.copyfileobj(src_f, out_f, length=1024 * 1024)
            tmp_target.replace(target)


def ensure_haas_ja_model(models_dir: Path = DEFAULT_MODELS_DIR) -> bool:
    """
    Download optional Haas-ja-v1.0-dialogue (quantized ONNX) model.
    Tries GitHub Releases asset first for speed/stability, then falls back to Hugging Face.
    """
    haas_dir = models_dir / HAAS_JA_DIRNAME
    if _is_haas_ja_complete(haas_dir):
        print(f"  [Cached] Optional Haas-ja-v1.0-dialogue model verified in {haas_dir}")
        return True

    print("[Optional] Fetching Haas-ja-v1.0-dialogue (quantized ONNX) Japanese model...")
    gh_url = _find_github_release_asset(HAAS_JA_GITHUB_ASSET)
    if gh_url:
        zip_path = models_dir / (HAAS_JA_GITHUB_ASSET + ".tmp")
        try:
            download_file(gh_url, zip_path, f"GitHub Release {HAAS_JA_GITHUB_ASSET}")
            _extract_haas_zip_safely(zip_path, haas_dir)
        except Exception as exc:
            print(f"  [WARN] GitHub Release download/extract failed ({exc}); falling back to Hugging Face...")
        finally:
            zip_path.unlink(missing_ok=True)

    if not _is_haas_ja_complete(haas_dir):
        haas_dir.mkdir(parents=True, exist_ok=True)
        for fn in HAAS_JA_FILES:
            download_file(HAAS_JA_HF_REPO + fn, haas_dir / fn, f"Haas-ja-dialogue {fn}")

    return _is_haas_ja_complete(haas_dir)


def ensure_models(
    models_dir: Path = DEFAULT_MODELS_DIR,
    with_parakeet: bool = True,
    with_asian_asr: bool = True,
    with_sense_voice: bool | None = None,
    with_haas_ja: bool = False,
) -> None:
    # Keep `with_sense_voice` accepted as a deprecated alias for backward compatibility.
    if with_sense_voice is not None:
        with_asian_asr = with_sense_voice

    models_dir.mkdir(parents=True, exist_ok=True)
    print("=" * 60)
    print("[INFO] Ensuring Required AI Models in:", models_dir)
    print("=" * 60)

    # 1. Silero VAD v6.3 (16kHz opset15, If-less ONNX, MIT)
    vad_file = models_dir / "silero_vad.onnx"
    if vad_file.exists() and vad_file.stat().st_size < SILERO_VAD_MIN_BYTES:
        print(f"[Upgrade] Replacing legacy Silero VAD v4 ({vad_file.stat().st_size:,} B) with v6.3 ...")
        vad_file.unlink(missing_ok=True)
    if not vad_file.exists():
        download_file(SILERO_VAD_URL, vad_file, "Silero VAD v6.3 ONNX (16k op15)")

    # 2. ReazonSpeech Zipformer INT8
    rz_dir = models_dir / "sherpa-onnx-zipformer-ja-en-reazonspeech-2025-01-17"
    if not (rz_dir.is_dir() and (rz_dir / "tokens.txt").is_file()):
        rz_tar = models_dir / "sherpa-onnx-zipformer-ja-en-reazonspeech-2025-01-17.tar.bz2"
        rz_url = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-zipformer-ja-en-reazonspeech-2025-01-17.tar.bz2"
        download_file(rz_url, rz_tar, "ReazonSpeech INT8 Zipformer")
        extract_tar_bz2(rz_tar, models_dir)
        rz_tar.unlink(missing_ok=True)

    # 3. Parakeet TDT 0.6B v3 INT8
    if with_parakeet:
        p_dir = models_dir / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"
        if not (p_dir.is_dir() and (p_dir / "tokens.txt").is_file()):
            p_tar = models_dir / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2"
            p_url = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2"
            download_file(p_url, p_tar, "Parakeet TDT 0.6B v3 INT8")
            extract_tar_bz2(p_tar, models_dir)
            p_tar.unlink(missing_ok=True)

    # 4. Asian ASR: Moonshine Streaming Tiny Zh (MIT) & Nemotron 3.5 ASR Streaming 0.6B (OpenMDW-1.1)
    if with_asian_asr:
        ms_zh_dir = models_dir / "moonshine-streaming-tiny-zh-onnx"
        for f in MOONSHINE_ZH_FILES:
            download_file(MOONSHINE_ZH_REPO + f, ms_zh_dir / f, f"Moonshine Zh {f}")

        nem_dir = models_dir / "sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-1120ms-int8"
        for f in NEMOTRON_FILES:
            download_file(NEMOTRON_REPO + f, nem_dir / f, f"Nemotron 3.5 {f}")

        # Remove legacy SenseVoice model directories left over from earlier versions
        for legacy_dir in (
            models_dir / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
            models_dir / "npu" / "sensevoice",
        ):
            if legacy_dir.is_dir():
                print(f"[Cleanup] Removing legacy model directory: {legacy_dir}")
                shutil.rmtree(legacy_dir, ignore_errors=True)

    # 5. SMaLL-100 CT2 INT8 (Hugging Face, MIT)
    small100_dir = models_dir / "small100-ct2-int8"
    small100_dir.mkdir(parents=True, exist_ok=True)
    for f in SMALL100_FILES:
        dst = small100_dir / f
        if not dst.exists() or dst.stat().st_size == 0:
            download_file(SMALL100_REPO + f, dst, f"SMaLL-100 {f}")

    # Remove legacy M2M-100 directory superseded by SMaLL-100
    legacy_m2m = models_dir / "mojicast-m2m100-ct2"
    if legacy_m2m.is_dir():
        print(f"[Cleanup] Removing legacy M2M-100 directory: {legacy_m2m}")
        shutil.rmtree(legacy_m2m, ignore_errors=True)

    # 6. FuguMT CT2 (Hugging Face)
    fugu_dir = models_dir / "mojicast-fugumt-ja-en-ct2"
    fugu_dir.mkdir(parents=True, exist_ok=True)
    fugu_files = ["model.bin", "config.json", "shared_vocabulary.json", "source.spm", "target.spm"]
    for f in fugu_files:
        dst = fugu_dir / f
        if not dst.exists() or dst.stat().st_size == 0:
            url = f"https://huggingface.co/ishiki-emo/mojicast-fugumt-ja-en-ct2/resolve/main/{f}"
            download_file(url, dst, f"FuguMT {f}")

    # 7. Optional Japanese Dialogue ASR (Haas-ja-v1.0-dialogue quantized ONNX)
    if with_haas_ja:
        if not ensure_haas_ja_model(models_dir):
            raise RuntimeError("Failed to download Haas-ja-v1.0-dialogue model files.")

    print("\n[SUCCESS] All required AI models verified in:", models_dir)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download required AI models for Hayamimi Polyglot.")
    parser.add_argument("--models-dir", type=str, default=str(DEFAULT_MODELS_DIR))
    parser.add_argument("--no-parakeet", action="store_true")
    parser.add_argument("--no-asian-asr", "--no-sense-voice", dest="no_asian_asr", action="store_true")
    parser.add_argument("--with-haas-ja", action="store_true", help="Also download optional Haas-ja-v1.0-dialogue model")
    args = parser.parse_args()
    ensure_models(
        models_dir=Path(args.models_dir),
        with_parakeet=not args.no_parakeet,
        with_asian_asr=not args.no_asian_asr,
        with_haas_ja=args.with_haas_ja,
    )


if __name__ == "__main__":
    main()
