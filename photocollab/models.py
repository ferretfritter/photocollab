"""Downloads the models, checking each one: python photocollab/models.py FOLDER

The Docker image holds them, so the app itself never downloads anything.
YuNet (MIT) finds faces and SFace (Apache 2.0) compares them. Both come from
https://github.com/opencv/opencv_zoo and run on this machine only.
SigLIP 2 by Google (Apache 2.0) compares photos with words. It comes from
https://huggingface.co/onnx-community/siglip2-base-patch16-256-ONNX and also runs here.
Its half for words is the small version, as that is just as good. The small version of the half for photos is much worse.
"""
import hashlib
import sys
import urllib.request
from pathlib import Path

ZOO = "https://media.githubusercontent.com/media/opencv/opencv_zoo/4.10.0/models/"
FINDER, COMPARER = "face_detection_yunet_2023mar.onnx", "face_recognition_sface_2021dec.onnx"
SIGLIP = "https://huggingface.co/onnx-community/siglip2-base-patch16-256-ONNX/resolve/d1114256522a37ffa257a0a58017348ab0058db2/"
PICTURES, TEXTS, TOKENIZER = "siglip2_base_256_vision.onnx", "siglip2_base_256_text.onnx", "siglip2_tokenizer.json"
MODELS = {
    FINDER: (ZOO + "face_detection_yunet/" + FINDER, "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    COMPARER: (ZOO + "face_recognition_sface/" + COMPARER, "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
    PICTURES: (SIGLIP + "onnx/vision_model.onnx", "f5cb16728a704703f05516ded628397e11dbca4de2eb5db04b0c0bcee988aa7a"),
    TEXTS: (SIGLIP + "onnx/text_model_quantized.onnx", "6f59b39d880c413042314b79302b74d0dd93b273caf8fbfdb1eb2df61a7fefd4"),
    TOKENIZER: (SIGLIP + "tokenizer.json", "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322"),
}


def download(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, (address, digest) in MODELS.items():
        with urllib.request.urlopen(address, timeout=120) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f"{name} is not the expected file")
        (folder / name).write_bytes(data)


if __name__ == "__main__":
    download(Path(sys.argv[1]))
