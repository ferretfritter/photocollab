"""Checks a finished image: docker run --rm -i -v "$PWD/tests:/app/tests:ro" IMAGE python - cpu|gpu < tools/check_image.py"""
import ctypes
import subprocess
import sys
from pathlib import Path

import anthropic  # noqa: F401, to see that it is there
import onnxruntime

from photocollab import config, contents, faces, playing, processor

folder, samples = config.Config().models, Path("/app/tests/faces")
finder, looker = faces.Engine(folder), contents.Engine(folder)
assert b"libx264" in subprocess.run([playing.program(), "-hide_banner", "-encoders"], capture_output=True, check=True).stdout
assert len(finder.find(samples / "collins.jpg")) == 1
assert looker.picture(samples / "collins.jpg") @ looker.text("an astronaut") > contents.ALIKE

# The check that a graphics card has to pass works for every model, with normal inputs. It is not used here otherwise.
for model in (finder.finder, finder.comparer, looker.pictures):
    assert processor._agree(model.session, model.session, model.shape)
print("The photo model takes", [part.shape for part in looker.pictures.session.get_inputs()])

if sys.argv[1] == "gpu":  # there is no graphics card here, but everything for one has to be in the image
    assert processor.GPU in onnxruntime.get_available_providers()
    onnxruntime.preload_dlls()
    parts = Path(onnxruntime.__file__).parent / "capi"
    ctypes.CDLL(str(parts / "libonnxruntime_providers_shared.so"), ctypes.RTLD_GLOBAL)
    ctypes.CDLL(str(parts / "libonnxruntime_providers_cuda.so"))
    assert finder.processor == looker.processor == {"gpu": None, "why": "The container was not given a GPU", "details": None}
else:
    assert finder.processor == looker.processor == {"gpu": None, "why": None, "details": None}
