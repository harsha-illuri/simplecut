"""Paints the title pictures with Qwen-Image-2512, on a Mac with 64 GB of memory. See README.md here.

paint.py JOBS.json FOLDER: jobs are [[name, prompt, seed], ...]. A picture that's already in the folder is left alone.
Takes about two minutes a picture: eight steps, with the Lightning adapter, instead of forty."""

import json
import sys
import time
from pathlib import Path

import mlx.core as mx
from huggingface_hub import hf_hub_download, snapshot_download
from mflux.models.common.config.model_config import ModelConfig
from mflux.models.common.schedulers.linear_scheduler import LinearScheduler
from mflux.models.qwen.variants.txt2img.qwen_image import QwenImage

STEPS = 8


def sigmas(self):
    """The noise schedule the adapter was trained with: evenly spaced, shifted by 3."""
    s = mx.linspace(1.0, 1.0 / STEPS, STEPS)
    return mx.concatenate([3 * s / (1 + 2 * s), mx.zeros(1)]).astype(mx.float32)


def main(jobs: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    LinearScheduler._get_sigmas = sigmas
    QwenImage.compute_guided_noise = staticmethod(lambda noise, noise_negative, guidance: noise)  # trained without guidance
    adapter = hf_hub_download("lightx2v/Qwen-Image-2512-Lightning", "Qwen-Image-2512-Lightning-8steps-V1.0-bf16.safetensors")
    model = QwenImage(model_config=ModelConfig.qwen_image(), model_path=snapshot_download("mflux-community/qwen-image-2512-mflux-q8"),
                      lora_paths=[adapter], lora_scales=[1.0], bake_lora=False)
    for name, prompt, seed in json.loads(jobs.read_text(encoding="utf-8")):
        if (out / f"{name}.png").exists():
            continue
        started = time.time()
        picture = model.generate_image(prompt=prompt, seed=seed, num_inference_steps=STEPS, width=1664, height=928, guidance=4.0,
                                       negative_prompt=" ")
        picture.image.save(out / f"{name}.png")
        print(name, round(time.time() - started), "s", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
