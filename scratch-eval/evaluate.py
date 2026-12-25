"""Throwaway: how well does the search model find things, and where should the cut-off be?"""
import hashlib, json, os, random, re, sys, time, zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlretrieve, urlopen
import numpy as np, onnxruntime as ort
from PIL import Image, ImageEnhance, ImageOps
from tokenizers import Tokenizer
REV = "d1114256522a37ffa257a0a58017348ab0058db2"
BASE = f"https://huggingface.co/onnx-community/siglip2-base-patch16-256-ONNX/resolve/{REV}/"
VIS, OLD = "onnx/" + sys.argv[1], sys.argv[2] == "old"
W = Path("/tmp/w"); W.mkdir(exist_ok=True)
def get(url, name):
    p = W / name
    urlretrieve(url, p); return p
files = {n: get(BASE + n, n.replace("/", "_")) for n in ["tokenizer.json", "tokenizer_config.json", "preprocessor_config.json", "config.json",
    VIS, "onnx/text_model_quantized.onnx"]}
for n, p in files.items(): print(n, p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
print(files["preprocessor_config.json"].read_text()); print(files["config.json"].read_text())
S = {n: ort.InferenceSession(str(files[n])) for n in files if n.endswith(".onnx") }
for n, s in S.items(): print(n, [(i.name, i.shape, i.type) for i in s.get_inputs()], [(o.name, o.shape) for o in s.get_outputs()])
tok = Tokenizer.from_file(str(files["tokenizer.json"]))
print("padding", tok.padding, "truncation", tok.truncation, tok.encode("a swimming pool").ids[:10])
from transformers import AutoTokenizer
ref = AutoTokenizer.from_pretrained("onnx-community/siglip2-base-patch16-256-ONNX", revision=REV)
print("reference", ref(["a swimming pool"], padding="max_length", max_length=64, truncation=True)["input_ids"][0][:10])
def ids(texts):
    out = np.zeros((len(texts), 64), np.int64)
    for r, t in zip(out, texts):
        i = [x for x in tok.encode(t.lower(), add_special_tokens=False).ids][:63] + [1]; r[:len(i)] = i
    return out
norm = lambda v: v / np.linalg.norm(v, axis=1, keepdims=True)
def text(model, texts):
    return norm(np.concatenate([S[model].run(["pooler_output"], {"input_ids": ids([t])})[0] for t in texts]))
ann = get("http://images.cocodataset.org/annotations/annotations_trainval2017.zip", "ann.zip")
z = zipfile.ZipFile(ann)
inst, caps = json.loads(z.read("annotations/instances_val2017.json")), json.loads(z.read("annotations/captions_val2017.json"))
info = {i["id"]: i for i in inst["images"]}
captions = defaultdict(str)
for c in caps["annotations"]: captions[c["image_id"]] += " " + c["caption"].lower()
WORDS = {"pool": r"\b(swimming )?pool\b(?! (table|cue|ball))", "beach": r"\bbeach\b", "snow": r"\bsnow", "christmas tree": r"christmas tree", "birthday cake": r"birthday cake",
         "wedding": r"\bwedding|bride\b", "baby": r"\bbaby\b(?! (elephant|giraffe|sheep|zebra|bear|cow))", "fireplace": r"fireplace", "lake": r"\blake\b", "baseball": r"baseball", "garden": r"\bgarden\b"}
must = {i for i, c in captions.items() if any(re.search(p, c) for w, p in WORDS.items() if w not in ("beach", "snow", "baseball"))}
rest = sorted(set(info) - must); random.seed(1); random.shuffle(rest)
pick = sorted(must) + rest[:1100]
def fetch(i):
    im = Image.open(urlopen(f"http://images.cocodataset.org/val2017/{info[i]['file_name']}", timeout=60)).convert("RGB"); im.thumbnail((480, 480)); return im
with ThreadPoolExecutor(32) as ex: images = list(ex.map(fetch, pick))
def faded(im):  # an old print: washed out and orange, every third one black and white
    im = ImageEnhance.Contrast(im).enhance(.6)
    return Image.merge("RGB", [c.point(lambda v, k=k: min(255, int(v * k + 20))) for c, k in zip(im.split(), (1.08, .92, .7))])
def pixels(im):
    a = np.asarray(im.resize((256, 256), Image.BILINEAR), np.uint8).transpose(2, 0, 1)[None]
    return (a / np.float32(127.5) - np.float32(1)).astype(np.float32)
def embed(model, ims):
    t = time.time(); v = norm(np.concatenate([S[model].run(["pooler_output"], {"pixel_values": pixels(i)})[0] for i in ims]))
    print(model, "seconds per photo", (time.time() - t) / len(ims), flush=True); return v
print("must", len(must), flush=True)
if OLD: images = [ImageOps.grayscale(i).convert("RGB") if n % 3 == 0 else faded(i) for n, i in enumerate(images)]
sets = {sys.argv[1] + " " + sys.argv[2]: embed(VIS, images)}
area = defaultdict(lambda: defaultdict(float))
for a in inst["annotations"]: area[a["category_id"]][a["image_id"]] += a["area"] / (info[a["image_id"]]["width"] * info[a["image_id"]]["height"])
labels = {}
for c in inst["categories"]:
    lab = np.array([1 if area[c["id"]].get(i, 0) > .02 else -1 if i in area[c["id"]] else 0 for i in pick])
    if (lab == 1).sum() >= 10: labels[c["name"]] = lab
for w, p in WORDS.items(): labels[w] = np.array([1 if re.search(p, captions[i]) else 0 for i in pick])
names = list(labels); print(len(names), "queries", len(pick), "photos", {w: int((labels[w] == 1).sum()) for w in WORDS})
def pr(keep, lab):
    k = keep & (lab >= 0); hit = (k & (lab == 1)).sum(); return hit / max(1, k.sum()), hit / (lab == 1).sum()
def ap(s, lab):
    o = np.argsort(-s[lab >= 0]); l = (lab[lab >= 0] == 1)[o]; return (np.cumsum(l) / np.arange(1, len(l) + 1))[l].mean()
V = list(sets.values())[0]
def T(q): return text("onnx/text_model_quantized.onnx", [q])[0]
print("---- pool by several wordings")
for q in ("pool", "a photo of pool", "a photo of a pool", "swimming pool", "a photo of a swimming pool", "a swimming pool in a backyard", "people in a pool", "pool table"):
    s = V @ T(q); o = np.argsort(-s)[:25]
    print(f"{q}: AP {ap(s, labels['pool']):.3f}", " ".join(f"{s[k]:.3f}{'+' if labels['pool'][k] else '-'}" for k in o))
for q in ("pool", "a photo of a swimming pool"):
    s = V @ T(q)
    for k in np.argsort(-s)[:14]: print("  ", q, f"{s[k]:.3f}", labels['pool'][k], captions[pick[k]][:230])
print("---- the ones labelled pool"); s = V @ T("a photo of a swimming pool")
for k in np.flatnonzero(labels["pool"]): print("  ", f"{s[k]:.3f}", captions[pick[k]][:230])
W1 = {"bare": ["{}"], "photo a": ["a photo of a {}"], "bare + photo": ["{}", "a photo of {}"], "four": ["{}", "a photo of a {}", "this is a photo of {}.", "an old photo of {}"]}
absent = ["submarine", "polar expedition", "helicopter", "volcano", "accordion", "xylophone", "igloo", "windmill", "tractor", "canoe"]
for wn, ts in W1.items():
    q = norm(np.mean([text("onnx/text_model_quantized.onnx", [t.format(n) for n in names]) for t in ts], axis=0))
    a = norm(np.mean([text("onnx/text_model_quantized.onnx", [t.format(n) for n in absent]) for t in ts], axis=0))
    sc, sa = V @ q.T, V @ a.T
    print(f"{wn}: mean AP {np.mean([ap(sc[:, j], labels[n]) for j, n in enumerate(names)]):.3f}; random photo score mean {sc.mean():.3f} sd {sc.std(0).mean():.4f}")
    rows = []
    for floor in np.arange(.05, .11, .005):
        for below in (.02, .03, .035, .04, .045, .05, .06, 1):
            P, R = map(np.array, zip(*[pr(sc[:, j] >= max(floor, sc[:, j].max() - below), labels[n]) for j, n in enumerate(names)]))
            rows.append((np.mean(2 * P * R / np.maximum(P + R, 1e-9)), floor, below, P.mean(), R.mean(), np.mean([(sa[:, j] >= max(floor, sa[:, j].max() - below)).sum() for j in range(len(absent))])))
    for r in sorted(rows, reverse=True)[:12]: print("   F1 %.3f floor %.3f below %.3f precision %.2f recall %.2f, photos for absent things %.1f" % r)
