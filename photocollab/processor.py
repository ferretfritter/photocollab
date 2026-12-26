"""Running the models on an NVIDIA graphics card (GPU) if there is one, and otherwise on the normal processor (CPU).

Only the image with the tag "gpu" can use a graphics card. Whatever goes wrong with the card, the work goes on
without it, and `Model.processor` says why.
"""
import ctypes
import functools
import logging
import os
import threading
import time
from pathlib import Path

import numpy as np
import onnxruntime

log = logging.getLogger("photocollab")

GPU, CPU = "CUDAExecutionProvider", "CPUExecutionProvider"
OLDEST_DRIVER = 12000  # the driver has to know CUDA 12
RETRY = 600  # seconds after which a card that failed is tried again, if there is work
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


def _memory() -> str:
    """How much memory of the graphics card is free, as a sentence, or nothing if the driver does not say."""
    try:
        driver, sizes, card = ctypes.CDLL("libnvidia-ml.so.1"), (ctypes.c_ulonglong * 3)(), ctypes.c_void_p()
        if driver.nvmlInit_v2() or driver.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(card)) or driver.nvmlDeviceGetMemoryInfo(card, sizes):
            return ""
        return f" {sizes[1] / 2**30:.1f} of its {sizes[0] / 2**30:.0f} GB are free now."
    except (OSError, AttributeError):
        return ""


def _agree(one: onnxruntime.InferenceSession, other: onnxruntime.InferenceSession, shape: tuple[int, ...]) -> bool:
    """Whether two sessions of a model give practically the same results. New faces are compared with those found earlier."""
    inputs = {one.get_inputs()[0].name: np.random.default_rng(1).uniform(-1, 1, shape).astype(np.float32)}
    for a, b in zip(one.run(None, inputs), other.run(None, inputs)):
        a, b = a.ravel(), b.ravel()
        if not np.linalg.norm(a - b) <= 0.02 * np.linalg.norm(b) + 1e-3:  # also when something is not a number
            return False
    return True


class Model:
    """A model that is ready to run. It can be used by several threads at once.

    `shape` is that of one normal input, to check a graphics card with. Without it, the model only runs on the CPU.
    """

    def __init__(self, path: Path, shape: tuple[int, ...] | None = None):
        self.path, self.shape, self.lock = path, shape, threading.Lock()
        self.card, self.why = graphics_card() if shape else (None, None)
        self.gpu, self.details, self.retry_at = self.card, None, None
        self.session = self._open()

    @property
    def processor(self) -> dict:
        """The name of the graphics card in use, or None and possibly why, with the error itself as `details`."""
        return {"gpu": self.gpu, "why": self.why, "details": self.details}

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
                elif not _agree(session, onnxruntime.InferenceSession(str(self.path), options, providers=[CPU]), self.shape):
                    log.warning("The GPU does not calculate %s like the CPU, so it is not used", self.path.name)
                    self.gpu, self.why = None, "The GPU gave other results than the CPU, so it is not used"
                else:
                    return session
            except Exception as error:
                session = None  # so that its memory is free
                self._give_up(error)
        return onnxruntime.InferenceSession(str(self.path), options, providers=[CPU])

    def _give_up(self, error: Exception) -> None:
        log.warning("The GPU failed on %s, so the CPU takes over", self.path.name, exc_info=error)
        error.__traceback__ = None  # it holds on to the session, and so to its memory
        self.gpu, self.details, self.retry_at = None, str(error)[:500] or type(error).__name__, time.monotonic() + RETRY
        full = any(sign in self.details.lower() for sign in ("allocate", "out of memory"))
        self.why = f"The GPU did not have enough free memory.{_memory()}" if full else "The GPU stopped working."
        self.why += " It is tried again later, when there are photos to look at, and at the next start"

    def _try_again(self) -> None:
        """Go back to a graphics card that failed a while ago, for example because another program needed its memory."""
        with self.lock:
            if self.retry_at and time.monotonic() >= self.retry_at:
                self.gpu, self.why, self.details, self.retry_at = self.card, None, None, None
                self.session = self._open()

    def run(self, outputs: list[str], inputs: dict) -> list:
        if self.retry_at and time.monotonic() >= self.retry_at:
            self._try_again()
        session = self.session
        try:
            return session.run(outputs, inputs)
        except Exception as error:
            if GPU not in session.get_providers():
                raise
            with self.lock:
                if self.session is session:  # no other thread was first
                    self.gpu = None
                    self.session = self._open()
                    session = None
                    self._give_up(error)
            return self.session.run(outputs, inputs)
