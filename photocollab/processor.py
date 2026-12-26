"""Running the models on an NVIDIA graphics card (GPU) if there is one, and otherwise on the normal processor (CPU).

Only the image with the tag "gpu" can use a graphics card. Whatever goes wrong with the card, the work goes on
without it, and `Model.processor` says why.
"""
import ctypes
import functools
import logging
import os
import threading
from pathlib import Path

import numpy as np
import onnxruntime

log = logging.getLogger("photocollab")

GPU, CPU = "CUDAExecutionProvider", "CPUExecutionProvider"
OLDEST_DRIVER = 12000  # the driver has to know CUDA 12
THREADS = max(1, (os.cpu_count() or 2) // 2)  # leave room for the website


def _ask_driver() -> tuple[str | None, str | None]:
    """The name of the graphics card, or None and what is wrong with it."""
    try:
        cuda = ctypes.CDLL("libcuda.so.1")
    except OSError:
        return None, "The container was not given a GPU"

    def call(name: str, *args) -> None:
        code = getattr(cuda, name)(*args)
        if code:
            text = ctypes.c_char_p()
            cuda.cuGetErrorName(code, ctypes.byref(text))
            raise OSError((text.value or b"").decode() or f"error {code}")

    try:
        version, count, card, name = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.create_string_buffer(100)
        call("cuInit", 0)
        call("cuDriverGetVersion", ctypes.byref(version))
        if version.value < OLDEST_DRIVER:
            return None, "The server's NVIDIA driver is too old. Version 525 or newer is needed"
        call("cuDeviceGetCount", ctypes.byref(count))
        if not count.value:
            return None, "The container was not given a GPU"
        call("cuDeviceGet", ctypes.byref(card), 0)
        call("cuDeviceGetName", name, len(name), card)
        return name.value.decode(errors="replace"), None
    except (OSError, AttributeError) as error:
        return None, f"The NVIDIA driver does not work: {error}"


def made_for_gpu() -> bool:
    """Whether this is the image that can use a graphics card."""
    return GPU in onnxruntime.get_available_providers()


@functools.cache
def graphics_card() -> tuple[str | None, str | None]:
    """The name of the graphics card to use, or None and why there is none. Without a reason, none is expected."""
    name, problem = _ask_driver()
    if not made_for_gpu():
        return None, f"There is a GPU ({name}), but this image cannot use it. The one with the tag gpu can" if name else None
    if name:
        onnxruntime.preload_dlls()  # CUDA itself, which is installed as Python packages
        log.info("Using the GPU: %s", name)
    else:
        log.warning("Not using a GPU. %s", problem)
    return name, problem


def _agree(one: onnxruntime.InferenceSession, other: onnxruntime.InferenceSession) -> bool:
    """Whether two sessions of a model give practically the same results. New faces are compared with those found earlier."""
    noise = np.random.default_rng(1)
    inputs = {part.name: noise.uniform(-1, 1, [side if isinstance(side, int) else 320 for side in part.shape]).astype(np.float32)
              for part in one.get_inputs()}
    for a, b in zip(one.run(None, inputs), other.run(None, inputs)):
        a, b = a.ravel(), b.ravel()
        if not np.linalg.norm(a - b) <= 0.02 * np.linalg.norm(b) + 1e-3:  # also when something is not a number
            return False
    return True


class Model:
    """A model that is ready to run. It can be used by several threads at once."""

    def __init__(self, path: Path, gpu: bool = True):
        self.path, self.lock = path, threading.Lock()
        self.gpu, self.why = graphics_card() if gpu else (None, None)
        self.session = self._open()

    @property
    def processor(self) -> dict:
        """The name of the graphics card in use, or None and possibly why."""
        return {"gpu": self.gpu, "why": self.why}

    def _open(self) -> onnxruntime.InferenceSession:
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = THREADS
        options.log_severity_level = 3
        if self.gpu:
            try:
                # Exact enough to give the same results as the CPU, and without trying out every way to calculate for each size.
                session = onnxruntime.InferenceSession(str(self.path), options, providers=[
                    (GPU, {"use_tf32": "0", "cudnn_conv_algo_search": "HEURISTIC", "arena_extend_strategy": "kSameAsRequested"}), CPU])
                if GPU not in session.get_providers():
                    self.gpu, self.why = None, "NVIDIA's libraries did not start. The container log has the details"
                elif not _agree(session, onnxruntime.InferenceSession(str(self.path), options, providers=[CPU])):
                    log.warning("The GPU does not calculate %s like the CPU, so it is not used", self.path.name)
                    self.gpu, self.why = None, "The GPU gave other results than the CPU, so it is not used"
                else:
                    return session
            except Exception as error:
                self._give_up(error)
        return onnxruntime.InferenceSession(str(self.path), options, providers=[CPU])

    def _give_up(self, error: Exception) -> None:
        log.warning("The GPU failed on %s, so the CPU takes over", self.path.name, exc_info=error)
        self.gpu, self.why = None, f"The GPU stopped working and is tried again at the next start: {str(error)[:200]}"

    def run(self, outputs: list[str], inputs: dict) -> list:
        session = self.session
        try:
            return session.run(outputs, inputs)
        except Exception as error:
            if GPU not in session.get_providers():
                raise
            with self.lock:
                if self.session is session:  # no other thread was first
                    self._give_up(error)
                    self.session = self._open()
            return self.session.run(outputs, inputs)
