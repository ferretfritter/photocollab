import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from photocollab import background, processor
from photocollab.faces import OUTPUTS

SHAPE = (1, 3, 64, 96)
shapes = []
YUNET = Path(processor.__file__).parent / "yunet.onnx"
PICTURE = {"input": np.zeros(SHAPE, np.float32)}
Real = processor.onnxruntime.InferenceSession


class Card:
    """Stands in for a session on a graphics card, which the tests do not have."""

    def __init__(self, path, options, providers):
        self.real = Real(path, options, providers=[processor.CPU])
        self.providers = [name if isinstance(name, str) else name[0] for name in providers]

    def get_providers(self):
        return self.providers

    def get_inputs(self):
        return self.real.get_inputs()

    def run(self, outputs, inputs):
        shapes.append(inputs["input"].shape)
        if processor.GPU in self.providers and self.broken:
            raise RuntimeError("CUDA out of memory")
        return [out + self.wrong for out in self.real.run(outputs, inputs)] if processor.GPU in self.providers else self.real.run(outputs, inputs)

    broken, wrong = False, 0


@pytest.fixture
def card(monkeypatch):
    monkeypatch.setattr(processor, "graphics_card", lambda: ("NVIDIA Pretend 3060", None))
    monkeypatch.setattr(processor.onnxruntime, "InferenceSession", Card)
    monkeypatch.setattr(Card, "broken", False)
    monkeypatch.setattr(Card, "wrong", 0)
    shapes.clear()
    return Card


def test_without_a_card_the_cpu_is_used():
    model = processor.Model(YUNET, SHAPE)
    assert model.processor["gpu"] is None and len(model.run(OUTPUTS, PICTURE)) == 12


def test_a_card_is_used_and_named(card):
    model = processor.Model(YUNET, SHAPE)
    assert model.processor == {"gpu": "NVIDIA Pretend 3060", "why": None, "details": None}
    assert set(shapes) == {SHAPE}  # the check must not use more memory than normal work
    assert len(model.run(OUTPUTS, PICTURE)) == 12


def test_the_cpu_takes_over_when_the_card_fails(card):
    model = processor.Model(YUNET, SHAPE)
    card.broken = True
    assert len(model.run(OUTPUTS, PICTURE)) == 12  # nothing is lost
    assert model.processor["gpu"] is None and "enough free memory" in model.processor["why"]
    assert model.processor["details"] == "CUDA out of memory"  # not in the sentence itself


def test_a_card_that_failed_is_tried_again_later(card, monkeypatch):
    model = processor.Model(YUNET, SHAPE)
    card.broken = True
    model.run(OUTPUTS, PICTURE)
    card.broken = False
    model.run(OUTPUTS, PICTURE)
    assert model.processor["gpu"] is None  # not at once
    now = processor.time.monotonic()
    monkeypatch.setattr(processor.time, "monotonic", lambda: now + processor.RETRY + 1)
    assert len(model.run(OUTPUTS, PICTURE)) == 12
    assert model.processor == {"gpu": "NVIDIA Pretend 3060", "why": None, "details": None}


def test_the_cpu_takes_over_when_the_libraries_do_not_load(card, monkeypatch):
    monkeypatch.setattr(card, "get_providers", lambda self: [processor.CPU])
    model = processor.Model(YUNET, SHAPE)
    assert model.processor["gpu"] is None and "did not start" in model.processor["why"]


@pytest.mark.parametrize("wrong", [.5, float("nan")])
def test_a_card_that_calculates_wrongly_is_not_used(card, wrong):
    card.wrong = wrong
    model = processor.Model(YUNET, SHAPE)
    assert model.processor["gpu"] is None and "other results" in model.processor["why"]


@pytest.mark.parametrize("can_use, name, problem, expected", [
    (False, None, "The container was not given a GPU", (None, None)),  # nobody asked for one
    (False, "RTX", None, (None, "There is a GPU (RTX), but this image cannot use it. The one with the tag gpu can")),
    (True, None, "The container was not given a GPU", (None, "The container was not given a GPU")),
    (True, "RTX", None, ("RTX", None))])
def test_the_reason_for_not_using_a_card(monkeypatch, can_use, name, problem, expected):
    monkeypatch.setattr(processor, "_ask_driver", lambda: (name, problem))
    monkeypatch.setattr(processor, "onnxruntime", SimpleNamespace(
        get_available_providers=lambda: [processor.GPU] if can_use else [], preload_dlls=lambda: None))
    assert processor.graphics_card.__wrapped__() == expected


def test_work_done_ahead_keeps_its_order_and_errors():
    def work(item):
        if item == 3:
            raise ValueError("three")
        return item * 2

    done = [(item, future.exception() or future.result()) for item, future in background.ahead(work, range(8), 3)]
    assert [item for item, _ in done] == list(range(8))
    assert str(done[3][1]) == "three" and done[7][1] == 14


def test_work_ahead_stops_when_nobody_waits_for_it():
    started = []
    for item, _ in background.ahead(lambda item: started.append(item), range(100), 2):
        if item == 5:
            break
    assert len(started) <= 10


def test_every_job_is_opened_before_the_first_one_works():
    """The owner can then see what all of them run on, also when nothing is waiting."""
    seen, stopping = [], threading.Event()

    class Known(background.Job):
        def open(self):
            self.status["processor"] = {"gpu": None, "why": None}

        def look(self, stopping):
            seen.append([job.status["processor"] is not None for job in jobs])
            stopping.set()

    class Broken(Known):
        def open(self):
            raise OSError("no model")

    jobs = [Broken(), Known(), Known()]
    background.run(jobs, stopping)
    assert seen[0] == [False, True, True] and jobs[0].status["error"]
