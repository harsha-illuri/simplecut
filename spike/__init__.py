"""The steps from footage to film."""

import os

# Libraries that report their use to their makers unless told not to. Set here, before anything can import them.
os.environ["ORT_DISABLE_TELEMETRY"] = "1"  # onnxruntime (voice detection), to Microsoft
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"  # huggingface_hub (model downloads)
os.environ["DO_NOT_TRACK"] = "1"
