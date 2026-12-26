"""Makes photocollab/yunet.onnx: uv run --with onnx python tools/build_yunet.py MODELS

The published YuNet takes one picture of 640 by 640. This is the same model, with the same weights,
for a picture of any size that can be divided by 32.
"""
import sys
from pathlib import Path

import onnx

root = Path(__file__).parent.parent
sys.path.insert(0, str(root))
from photocollab import models  # noqa: E402

model = onnx.load(Path(sys.argv[1]) / models.FINDER)
graph = model.graph
del graph.value_info[:]
for side, name in zip(graph.input[0].type.tensor_type.shape.dim[2:], ("height", "width")):
    side.dim_param = name
for output in graph.output:
    output.type.tensor_type.shape.dim[1].dim_param = "places_" + output.name.split("_")[1]
onnx.checker.check_model(model)
onnx.save(model, root / "photocollab" / "yunet.onnx")
