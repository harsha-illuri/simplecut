"""Makes painted pictures 4K with SeedVR2, which redraws fine detail rather than blurring it (Mac only, through mflux).

    "$(uv tool dir)/mflux/bin/python" tools/openings/enlarge.py PICTURES OUT
"""
import sys
import time
from pathlib import Path

import mlx.core as mx
from mflux.models.common.config.model_config import ModelConfig
from mflux.models.common.vae.tiling_config import TilingConfig
from mflux.models.seedvr2.variants.upscale.seedvr2 import SeedVR2

src, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
model = None
for f in sorted(src.glob("*.png")):
    if (out / f.name).exists():
        continue
    if model is None:
        model = SeedVR2(model_config=ModelConfig.seedvr2_7b())
        model.tiling_config = TilingConfig()
    t = time.time()
    model.generate_image(seed=1, image_path=f, resolution=2160).image.save(out / f.name)
    mx.clear_cache()
    print(f.name, round(time.time() - t), "s", round(mx.get_peak_memory() / 1e9, 1), "GB", flush=True)
