# Software, models and pictures by others

SimpleCut itself is under [GPL-3.0](LICENSE). It stands on the work below. Inside the app, full license texts are in
`SimpleCut.app/Contents/Resources/licenses`, `…/Resources/engine/licenses`, and beside each Python library. On Windows they're in
`resources\licenses` and `resources\engine\licenses`, in the folder SimpleCut is installed in. On Linux nothing is packed:
`install.sh` downloads each part from its maker, with its license, and uses your system's own FFmpeg.

## Inside the app

| What | License |
| --- | --- |
| [FFmpeg](https://ffmpeg.org) 8.1.4, with x264, zimg and vid.stab | GPL-3.0 (as built here), GPL-2.0-or-later, WTFPL, GPL-2.0-or-later |
| On Windows: [FFmpeg 8.1.2](https://github.com/GyanD/codexffmpeg/releases/tag/8.1.2), the "essentials" build by [Gyan Doshi](https://www.gyan.dev/ffmpeg/builds/), with x264, x265, zimg, vid.stab and others its `README-ffmpeg.txt` lists | GPL-3.0 |
| On Windows: Microsoft's C++ runtime, from [msvc-runtime](https://pypi.org/project/msvc-runtime/) | Microsoft's redistributable license |
| [Electron](https://www.electronjs.org) and Chromium | MIT; Chromium's many are in `LICENSES.chromium.html` |
| [React](https://react.dev), [TanStack Query](https://tanstack.com/query) | MIT |
| [Mediabunny](https://mediabunny.dev) | MPL-2.0 |
| [Onest](https://github.com/googlefonts/onest), the typeface | SIL Open Font License 1.1 |
| Anton, Bricolage Grotesque, Fraunces, Gloock, Instrument Serif and Young Serif, for titles, from [Google Fonts](https://fonts.google.com) | SIL Open Font License 1.1, [texts](engine/openings/fonts) |
| [Python](https://www.python.org) 3.12, from [python-build-standalone](https://github.com/astral-sh/python-build-standalone) | PSF-2.0 and others |
| [PyTorch](https://pytorch.org), torchaudio | BSD-3-Clause and others |
| [Transformers](https://github.com/huggingface/transformers), [ONNX Runtime](https://onnxruntime.ai) | Apache-2.0, MIT |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [CTranslate2](https://github.com/OpenNMT/CTranslate2) | MIT |
| [TransNetV2](https://github.com/soCzech/TransNetV2), with its model | MIT |
| [Beat This](https://github.com/CPJKU/beat_this) | MIT |
| [OpenCV](https://opencv.org) (its package contains FFmpeg libraries, LGPL-2.1) | Apache-2.0 |
| [PyAV](https://github.com/PyAV-Org/PyAV) (its package contains [FFmpeg libraries](https://github.com/PyAV-Org/pyav-ffmpeg)) | BSD-3-Clause; FFmpeg's own licenses |
| [python-soxr](https://github.com/dofuuz/python-soxr) | LGPL-2.1-or-later |
| [FastAPI](https://fastapi.tiangolo.com), [Uvicorn](https://www.uvicorn.org), [HTTPX](https://www.python-httpx.org), [NumPy](https://numpy.org) | MIT, BSD-3-Clause |

`uv.lock` and `desktop/pnpm-lock.yaml` name every library and its exact version.

**Source code.** Every release has the exact sources of FFmpeg (for Mac and Windows), x264, zimg and vid.stab attached. `desktop/scripts/ffmpeg.sh` builds
them. The Windows FFmpeg is made from [this commit](https://github.com/FFmpeg/FFmpeg/commit/38b88335f9); its maker's
[scripts and library versions](https://www.gyan.dev/ffmpeg/builds/) say how. `desktop/scripts/engine.py` names the exact file and its checksum.

## Downloaded when you use them

| What | From | License |
| --- | --- | --- |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | github.com | MIT |
| Qwen3.5 9B, Qwen3.6 35B | huggingface.co/unsloth | Apache-2.0 |
| [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp), which paints titles (optional, like the next three) | github.com | MIT |
| Z-Image Turbo, with its image decoder | huggingface.co | Apache-2.0 |
| Qwen3 4B Instruct 2507, which reads the words for it | huggingface.co | Apache-2.0 |
| [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) x4plus anime 6B, which enlarges the picture | github.com | BSD-3-Clause |
| YuNet and SFace, for faces | OpenCV Zoo, github.com | MIT, Apache-2.0 |
| YOLOX-s, for people and animals | Megvii, github.com | Apache-2.0 |
| AST, for sounds | huggingface.co/MIT | BSD-3-Clause |
| Whisper small, for speech | huggingface.co/Systran | MIT |
| Beat This model | cloud.cp.jku.at | MIT |
| PyTorch for NVIDIA cards, on Windows | download.pytorch.org | BSD-3-Clause; NVIDIA's CUDA license |
| On Linux, by `install.sh`: [uv](https://github.com/astral-sh/uv), [Node.js](https://nodejs.org), [pnpm](https://pnpm.io) | github.com, nodejs.org, npmjs.com | MIT or Apache-2.0, MIT, MIT |
| On Linux, by `install.sh`: PyTorch, with NVIDIA's CUDA libraries for an NVIDIA card | pypi.org or download.pytorch.org | BSD-3-Clause; NVIDIA's CUDA license |

## Pictures

The photos in the introduction are in the public domain (CC0): [where each is from](desktop/src/renderer/welcome/SOURCES.md).

The pictures behind full-screen titles were made for SimpleCut with an image model, on one Mac:
[how](tools/openings/README.md). They're under the same license as the rest of SimpleCut.

Songs you find in the app come from [Openverse](https://openverse.org) with their own licenses. SimpleCut lists the credits
a song asks for when you export.
