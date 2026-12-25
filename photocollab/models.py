"""Downloads the models, checking each one: python photocollab/models.py FOLDER

The Docker image holds them, so the app itself never downloads anything.
YuNet (MIT) finds faces and SFace (Apache 2.0) compares them. Both come from
https://github.com/opencv/opencv_zoo and run on this machine only.
"""
import hashlib
import sys
import urllib.request
from pathlib import Path

ZOO = "https://media.githubusercontent.com/media/opencv/opencv_zoo/4.10.0/models/"
FINDER, COMPARER = "face_detection_yunet_2023mar.onnx", "face_recognition_sface_2021dec.onnx"
MODELS = {
    FINDER: (ZOO + "face_detection_yunet/" + FINDER, "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    COMPARER: (ZOO + "face_recognition_sface/" + COMPARER, "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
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
