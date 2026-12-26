"""Checks a finished image: docker run --rm -i -v "$PWD/tests:/app/tests:ro" IMAGE python - cpu|gpu < tools/check_image.py"""
import ctypes
import sys
from pathlib import Path

import onnxruntime

from photocollab import config, contents, faces, processor

folder, samples = config.Config().models, Path("/app/tests/faces")
finder, looker = faces.Engine(folder), contents.Engine(folder)
assert len(finder.find(samples / "collins.jpg")) == 1
assert looker.picture(samples / "collins.jpg") @ looker.text("an astronaut") > contents.ALIKE

if sys.argv[1] == "gpu":  # there is no graphics card here, but everything for one has to be in the image
    assert processor.GPU in onnxruntime.get_available_providers()
    onnxruntime.preload_dlls()
    parts = Path(onnxruntime.__file__).parent / "capi"
    ctypes.CDLL(str(parts / "libonnxruntime_providers_shared.so"), ctypes.RTLD_GLOBAL)
    ctypes.CDLL(str(parts / "libonnxruntime_providers_cuda.so"))
    assert finder.processor == looker.processor == {"gpu": None, "why": "The container was not given a GPU"}
else:
    assert finder.processor == looker.processor == {"gpu": None, "why": None}
