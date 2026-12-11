"""BioMedLM in-process: 4-bit NF4 base + QLoRA adapter, float16 compute (§III-C, P4b.11).

``BioMedLMEngine`` holds the model and does generation; it is used both by the in-process
provider (``LLM_PROVIDER=biomedlm_local``, only when ``torch.cuda.is_available()``) and by
``ml/inference_server`` (which copies ``backend/app`` into its image), so loading, merging,
prompting and decoding exist in one place.

UNTESTED ON A GPU HERE: the development machine has no CUDA device. CPU unit tests cover the
provider wrapper and the text post-processing with a fake engine; the model-loading path runs
only on a T4 (Kaggle/Colab/GPU host).

Merging (paper: "adapters merged into the 4-bit NF4 weights"): PEFT's ``merge_and_unload`` on a
bitsandbytes 4-bit model dequantizes each target weight, adds the LoRA delta and re-quantizes,
which introduces rounding error (PEFT docs, "Merging adapters into quantized weights"). The
engine therefore compares next-token predictions on a probe prompt before and after the merge;
if fewer than ``merge_min_agreement`` of positions agree, or the merge raises, it reloads and
serves base + adapter UNMERGED and records why in ``info()`` (documented deviation).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from app.llm.base import LLMError, LLMText, UnavailableProvider, parse_phrase_list
from app.pipeline.generator import (
    EOS,
    GEN_CAP,
    MAX_CTX,
    build_biomedlm_prompt,
    count_tokens,
    format_extract_prompt,
)

log = logging.getLogger(__name__)

BASE_MODEL = "stanford-crfm/BioMedLM"
EXTRACT_MAX_NEW = 60  # P4b.11
EXPLAIN_MAX_NEW = GEN_CAP  # 07 §4: the budget reserves exactly this many tokens (see docstring)
PROBE_PROMPT = format_extract_prompt("I have had a fever, a dry cough and a sore throat for 3 days")


def postprocess(generated: str) -> str:
    """Cut generated text at the first section marker or EOS (decoding stop rule, 07 §3 step 1)."""
    text = generated.split(EOS, 1)[0]
    text = re.split(r"\n?#{2,}", text, maxsplit=1)[0]
    return text.strip()


class BioMedLMEngine:
    def __init__(
        self,
        base_model: str = BASE_MODEL,
        adapter_dir: str | os.PathLike | None = None,
        *,
        merge: bool = True,
        merge_min_agreement: float = 0.95,
        max_ctx: int = MAX_CTX,
        extract_max_new: int = EXTRACT_MAX_NEW,
        explain_max_new: int = EXPLAIN_MAX_NEW,
        repetition_penalty: float = 1.1,
        no_repeat_ngram_size: int = 3,
    ) -> None:
        self.base_model = base_model
        self.adapter_dir = str(adapter_dir) if adapter_dir else None
        self.merge = merge
        self.merge_min_agreement = merge_min_agreement
        self.max_ctx = max_ctx
        self.extract_max_new = extract_max_new
        self.explain_max_new = explain_max_new
        self.repetition_penalty = repetition_penalty
        self.no_repeat_ngram_size = no_repeat_ngram_size
        self.model: Any = None
        self.tokenizer: Any = None
        self.merged = False
        self.merge_note = "not loaded"
        self.load_seconds: float | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ loading (GPU only)
    def _bnb_config(self) -> Any:
        import torch
        from transformers import BitsAndBytesConfig

        return BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.float16,  # T4 has no bfloat16
            bnb_4bit_use_double_quant=True,
        )

    def _load_unmerged(self) -> Any:
        import torch
        from transformers import AutoModelForCausalLM

        base = AutoModelForCausalLM.from_pretrained(
            self.base_model,
            quantization_config=self._bnb_config(),
            dtype=torch.float16,
            device_map={"": 0},
        )
        if not self.adapter_dir:
            return base.eval()
        from peft import PeftModel

        return PeftModel.from_pretrained(base, self.adapter_dir).eval()

    def _probe_logits(self, model: Any) -> Any:
        import torch

        enc = self.tokenizer(PROBE_PROMPT, return_tensors="pt").to(model.device)
        with torch.no_grad():
            return model(**enc).logits.float()

    def load(self) -> None:
        with self._lock:
            if self.model is not None:
                return
            from transformers import AutoTokenizer

            t0 = time.perf_counter()
            self.tokenizer = AutoTokenizer.from_pretrained(self.base_model)
            if self.tokenizer.pad_token is None:  # GPT-2 has no pad token
                self.tokenizer.pad_token = self.tokenizer.eos_token
            model = self._load_unmerged()
            self.merged, self.merge_note = False, "no adapter" if not self.adapter_dir else ""
            if self.adapter_dir and self.merge:
                try:
                    before = self._probe_logits(model)
                    merged = model.merge_and_unload()
                    after = self._probe_logits(merged)
                    agree = (before.argmax(-1) == after.argmax(-1)).float().mean().item()
                    if agree >= self.merge_min_agreement:
                        model, self.merged = merged, True
                        self.merge_note = f"merged into 4-bit weights; probe agreement {agree:.3f}"
                    else:
                        self.merge_note = (
                            f"merge degraded output (probe agreement {agree:.3f}); unmerged"
                        )
                        del merged
                        model = self._load_unmerged()
                except Exception as e:  # noqa: BLE001 - fall back to unmerged
                    self.merge_note = f"merge failed ({type(e).__name__}: {e}); unmerged"
                    model = self._load_unmerged()
            elif self.adapter_dir:
                self.merge_note = "merge disabled; serving base + adapter unmerged"
            self.model = model
            self.load_seconds = time.perf_counter() - t0
            log.info("BioMedLM loaded in %.1fs: %s", self.load_seconds, self.merge_note)

    # ------------------------------------------------------------------ generation
    def generate(self, prompt: str, max_new_tokens: int) -> str:
        import torch

        self.load()
        tok = self.tokenizer
        enc = tok(prompt, return_tensors="pt").to(self.model.device)
        n_in = enc["input_ids"].shape[1]
        if n_in + max_new_tokens > self.max_ctx:
            raise LLMError(f"prompt too long: {n_in} + {max_new_tokens} > {self.max_ctx}")
        with self._lock, torch.no_grad():
            out = self.model.generate(
                **enc,
                max_new_tokens=max_new_tokens,
                do_sample=False,
                repetition_penalty=self.repetition_penalty,
                no_repeat_ngram_size=self.no_repeat_ngram_size,
                eos_token_id=tok.eos_token_id,
                pad_token_id=tok.pad_token_id,
            )
        return postprocess(tok.decode(out[0, n_in:], skip_special_tokens=False))

    def extract_prompt(self, complaint: str) -> str:
        budget = self.max_ctx - self.extract_max_new
        words = complaint.split()
        prompt = format_extract_prompt(complaint)
        while words and count_tokens(prompt, self.tokenizer) > budget:
            words = words[: int(len(words) * 0.9)]
            prompt = format_extract_prompt(" ".join(words))
        return prompt

    def extract(self, complaint: str) -> list[str]:
        self.load()
        return parse_phrase_list(
            self.generate(self.extract_prompt(complaint), self.extract_max_new)
        )

    def explain(
        self, complaint: str, candidates: list[tuple[str, float]], passages: list[str]
    ) -> LLMText:
        self.load()
        prompt, trimmed = build_biomedlm_prompt(
            complaint, candidates, passages, self.tokenizer, self.max_ctx, self.explain_max_new
        )
        return LLMText(self.generate(prompt, self.explain_max_new), trimmed=trimmed)

    def info(self) -> dict:
        return {
            "base_model": self.base_model,
            "adapter_dir": self.adapter_dir,
            "loaded": self.model is not None,
            "merged": self.merged,
            "merge_note": self.merge_note,
            "load_seconds": self.load_seconds,
            "extract_max_new_tokens": self.extract_max_new,
            "explain_max_new_tokens": self.explain_max_new,
        }


class BioMedLMLocalProvider:
    name = "biomedlm_local"

    def __init__(self, engine: Any, timeout: float = 30.0) -> None:
        self.engine = engine
        self.timeout = timeout

    async def extract_symptom_phrases(self, complaint: str) -> list[str]:
        return await asyncio.to_thread(self.engine.extract, complaint)

    async def explain(
        self, complaint: str, candidates: list[tuple[str, float]], passages: list[str]
    ) -> str:
        out = await asyncio.to_thread(self.engine.explain, complaint, candidates, passages)
        if not str(out).strip():
            raise LLMError("biomedlm_local: empty explanation")
        return out


def default_adapter_dir() -> Path:
    env = os.environ.get("BIOMEDLM_ADAPTER_DIR")
    if env:
        return Path(env)
    artifacts = os.environ.get("ARTIFACTS_DIR")
    if artifacts:
        return Path(artifacts) / "biomedlm_lora"
    return Path(__file__).resolve().parents[3] / "ml" / "artifacts" / "biomedlm_lora"


def make_local_provider() -> Any:
    """In-process BioMedLM only when CUDA and the adapter exist; else a fail-fast stand-in.

    Cheap checks come first so a CPU-only host (the owner's laptop, the API image without
    torch) never imports torch: no NVIDIA device node / driver -> unavailable at once."""
    import importlib.util
    import shutil

    if not (Path("/dev/nvidia0").exists() or shutil.which("nvidia-smi")):
        return UnavailableProvider("biomedlm_local", "no NVIDIA GPU on this host")
    if importlib.util.find_spec("torch") is None:
        return UnavailableProvider("biomedlm_local", "torch not installed")
    import torch

    if not torch.cuda.is_available():
        return UnavailableProvider("biomedlm_local", "no CUDA device")
    adapter = default_adapter_dir()
    if not (adapter / "adapter_config.json").exists():
        return UnavailableProvider("biomedlm_local", f"adapter not found at {adapter}")
    engine = BioMedLMEngine(os.environ.get("BIOMEDLM_BASE", BASE_MODEL), adapter)
    return BioMedLMLocalProvider(engine)
