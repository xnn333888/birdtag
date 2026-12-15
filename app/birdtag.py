#!/usr/bin/env python3
"""
birdtag —— 给相册里的鸟照片自动识别鸟种（Docker，适用于飞牛 fnOS、群晖、Unraid、普通 Linux 等）

扫描照片目录 -> YOLO 找出照片里的鸟 -> BioCLIP-2 识别鸟种（全球约 1 万种鸟）
-> 按鸟种建立文件夹（硬链接，不占额外空间）-> 可选把鸟名写进照片关键词。

原始照片默认只读不改；只有 WRITE_METADATA=embed 时才会写入照片文件。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("birdtag")

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".tif", ".tiff", ".bmp"}
UNSURE_DIR = "_待确认"
REPORT_NAME = "识别结果.csv"
# NAS 系统的缩略图、回收站等目录（群晖 @eaDir、飞牛/通用 #recycle、威联通 .@__thumb 等）
DEFAULT_EXCLUDE = ["@eaDir", "#recycle", "@Recycle", ".@__thumb", "@Transcode"]


# ---------------------------------------------------------------- config

def env(name: str, default: str) -> str:
    return os.environ.get(name, default).strip()


@dataclass
class Config:
    photo_dirs: list[Path]
    output_dir: Path
    data_dir: Path
    names_file: Path
    model: str = "bioclip-2"          # bioclip-2 (更准) 或 bioclip (更快、更省内存)
    yolo_model: str = "yolo11n.pt"
    det_conf: float = 0.25            # 检测“是鸟”的置信度门槛
    det_imgsz: int = 960              # 检测分辨率，越大越能找到小鸟，越慢
    max_birds: int = 5                # 每张照片最多识别几只鸟
    min_score: float = 0.30           # 鸟种置信度低于此值放进 _待确认
    link_mode: str = "hardlink"       # hardlink / symlink / copy / none
    write_metadata: str = "none"      # none / embed / sidecar
    threads: int = 2
    scan_interval: int = 60           # 分钟；0 表示只跑一次
    exclude: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE))
    learn: bool = True               # 从你改过/确认过的鸟里学习
    learn_threshold: float = 0.80    # 和你的样本相似度超过这个值，就主要参考你的样本
    region: str = ""                 # "china"：优先在郑四名录（中国有分布）的鸟里选
    region_penalty: float = 0.1      # REGION=china 时，国外鸟种的概率乘以这个数

    @classmethod
    def from_env(cls) -> "Config":
        here = Path(__file__).resolve().parent
        default_names = here.parent / "data" / "bird_names.tsv"
        if not default_names.exists():
            default_names = Path("/app/data/bird_names.tsv")
        return cls(
            photo_dirs=[Path(p) for p in re.split(r"[;,]", env("PHOTO_DIRS", "/photos")) if p.strip()],
            output_dir=Path(env("OUTPUT_DIR", "/output")),
            data_dir=Path(env("DATA_DIR", "/data")),
            names_file=Path(env("NAMES_FILE", str(default_names))),
            model=env("BIOCLIP_MODEL", "bioclip-2"),
            yolo_model=env("YOLO_MODEL", "yolo11n.pt"),
            det_conf=float(env("DET_CONF", "0.25")),
            det_imgsz=int(env("DET_IMGSZ", "960")),
            max_birds=int(env("MAX_BIRDS", "5")),
            min_score=float(env("MIN_SCORE", "0.30")),
            link_mode=env("LINK_MODE", "hardlink").lower(),
            write_metadata=env("WRITE_METADATA", "none").lower(),
            threads=int(env("THREADS", "2")),
            scan_interval=int(env("SCAN_INTERVAL", "60")),
            exclude=[e for e in re.split(r"[;,]", env("EXCLUDE", ";".join(DEFAULT_EXCLUDE))) if e],
            learn=env("LEARN", "true").lower() not in ("0", "false", "no", "off"),
            learn_threshold=float(env("LEARN_THRESHOLD", "0.80")),
            region=env("REGION", "").lower(),
            region_penalty=float(env("REGION_PENALTY", "0.1")),
        )


# ---------------------------------------------------------------- names

class BirdNames:
    """学名 / 英文名 -> 中文名。"""

    def __init__(self, path: Path):
        self.by_sci: dict[str, tuple[str, str]] = {}
        self.extra: dict[str, tuple[str, str, str]] = {}  # sci -> (目, 科, 科学名)
        self.accepted: dict[str, str] = {}               # 旧学名 -> 现行学名
        self.sci_by_en: dict[str, str] = {}
        self.sci_by_zh: dict[str, str] = {}
        self.species: list[tuple[str, str, str, str, bool]] = []  # (学名, 中文, 英文, 科, 中国有分布)
        self.china: set[str] = set()
        self.digest = ""
        self.by_en: dict[str, str] = {}
        if not path.exists():
            log.warning("找不到中文鸟名表 %s，将只显示英文名/学名", path)
            return
        self.digest = hashlib.md5(path.read_bytes()).hexdigest()[:12]
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.startswith("#") or not line.strip():
                    continue
                parts = line.rstrip("\n").split("\t")
                if len(parts) < 3:
                    continue
                sci, zh, en = parts[0], parts[1], parts[2]
                self.by_sci[sci.lower()] = (zh, en)
                if len(parts) >= 6:
                    self.extra[sci.lower()] = (parts[3], parts[4], parts[5])
                if len(parts) >= 7 and parts[6]:
                    self.accepted[sci.lower()] = parts[6]
                    if parts[6] == sci:
                        if en:
                            self.sci_by_en.setdefault(self._norm_en(en), sci)
                        if zh:
                            self.sci_by_zh.setdefault(zh, sci)
                        in_china = len(parts) >= 8 and parts[7] == "1"
                        if in_china:
                            self.china.add(sci)
                        self.species.append((sci, zh, en, parts[4] if len(parts) > 4 else "", in_china))
                if zh and en:
                    self.by_en.setdefault(self._norm_en(en), zh)

    @staticmethod
    def _norm_en(s: str) -> str:
        return re.sub(r"[^a-z]", "", s.lower().replace("grey", "gray"))

    def zh(self, sci: str, en: str = "") -> str:
        hit = self.by_sci.get(sci.strip().lower())
        if hit and hit[0]:
            return hit[0]
        if en:
            return self.by_en.get(self._norm_en(en), "")
        return ""

    def canonical(self, sci: str, en: str = "") -> str:
        """把模型给的学名统一成现行名录学名，同一种鸟不会因为新旧学名被算成两种。"""
        hit = self.accepted.get(sci.strip().lower())
        if hit:
            return hit
        if en:
            hit = self.sci_by_en.get(self._norm_en(en))
            if hit:
                return hit
        return sci

    def lookup(self, name: str) -> str:
        """中文名 / 英文名 / 学名 -> 现行学名，找不到返回空。"""
        name = (name or "").strip()
        if not name:
            return ""
        return (self.sci_by_zh.get(name) or self.accepted.get(name.lower())
                or self.sci_by_en.get(self._norm_en(name)) or "")

    def search(self, q: str, limit: int = 30) -> list[dict]:
        q = (q or "").strip().lower()
        if not q:
            return []
        hits = []
        for sci, zh, en, fam, cn in self.species:
            fields = (zh.lower(), en.lower(), sci.lower())
            if q in fields:
                rank = 0
            elif any(f.startswith(q) for f in fields):
                rank = 1
            elif any(q in f for f in fields) or (fam and q in fam):
                rank = 2
            else:
                continue
            hits.append((rank, 0 if cn else 1, len(zh or en), sci, zh, en, fam, cn))
        hits.sort()
        return [{"sci": h[3], "zh": h[4], "en": h[5], "family": h[6], "china": h[7]} for h in hits[:limit]]

    def taxon(self, sci: str) -> tuple[str, str, str]:
        return self.extra.get(sci.strip().lower(), ("", "", ""))

    def en(self, sci: str, fallback: str = "") -> str:
        hit = self.by_sci.get(sci.strip().lower())
        return (hit[1] if hit and hit[1] else fallback) or ""


# ---------------------------------------------------------------- results

@dataclass
class Prediction:
    sci: str
    en: str
    zh: str
    score: float
    box: tuple[int, int, int, int] = (0, 0, 0, 0)
    det_conf: float = 0.0
    alternatives: list[tuple[str, float]] = field(default_factory=list)
    mem: dict | None = None   # 参考了你的样本：{"sci", "n", "sim", "w"}

    @property
    def label(self) -> str:
        return self.zh or self.en or self.sci

    def to_dict(self) -> dict:
        return {
            "sci": self.sci, "en": self.en, "zh": self.zh, "score": round(self.score, 4),
            "box": list(self.box), "det_conf": round(self.det_conf, 3),
            "alternatives": [[n, round(s, 4)] for n, s in self.alternatives],
            **({"mem": self.mem} if self.mem else {}),
        }


# ---------------------------------------------------------------- image loading

_heif_registered = False


def open_image(path: Path):
    global _heif_registered
    from PIL import Image, ImageOps
    if not _heif_registered:
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        _heif_registered = True
    img = Image.open(path)
    img = ImageOps.exif_transpose(img)
    return img.convert("RGB")


def _ratio(v) -> float:
    try:
        return float(v)
    except TypeError:
        return v[0] / v[1] if v[1] else 0.0


def read_photo_meta(path: Path) -> tuple[float | None, float | None, str]:
    """读取照片的 GPS 坐标(WGS84)和拍摄时间。没有就返回 None / 文件修改时间。"""
    lat = lon = None
    taken = ""
    try:
        from PIL import Image
        global _heif_registered
        if not _heif_registered:
            try:
                import pillow_heif
                pillow_heif.register_heif_opener()
            except ImportError:
                pass
            _heif_registered = True
        with Image.open(path) as im:
            exif = im.getexif()
            gps = exif.get_ifd(0x8825)
            if gps and 2 in gps and 4 in gps:
                la = sum(_ratio(x) / 60 ** i for i, x in enumerate(gps[2]))
                lo = sum(_ratio(x) / 60 ** i for i, x in enumerate(gps[4]))
                if str(gps.get(1, "N")).upper().startswith("S"):
                    la = -la
                if str(gps.get(3, "E")).upper().startswith("W"):
                    lo = -lo
                if -90 <= la <= 90 and -180 <= lo <= 180 and (abs(la) > 1e-6 or abs(lo) > 1e-6):
                    lat, lon = round(la, 6), round(lo, 6)
            sub = exif.get_ifd(0x8769)
            dt = sub.get(36867) or sub.get(36868) or exif.get(306)
            if dt:
                dt = str(dt).strip().replace("\x00", "")
                m = re.match(r"(\d{4})[:-](\d{2})[:-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})", dt)
                if m and m.group(1) != "0000":
                    taken = "{}-{}-{} {}:{}:{}".format(*m.groups())
    except Exception as e:
        log.debug("读取 EXIF 失败 %s：%s", path, e)
    if not taken:
        try:
            taken = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime))
        except OSError:
            pass
    return lat, lon, taken


def crop_box(img, box, pad: float = 0.15):
    w, h = img.size
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    x1 = max(0, int(x1 - bw * pad)); y1 = max(0, int(y1 - bh * pad))
    x2 = min(w, int(x2 + bw * pad)); y2 = min(h, int(y2 + bh * pad))
    return img.crop((x1, y1, x2, y2))


# ---------------------------------------------------------------- models

class YoloBirdDetector:
    BIRD_CLASS = 14  # COCO: bird

    def __init__(self, cfg: Config):
        from ultralytics import YOLO
        model_dir = cfg.data_dir / "models"
        model_dir.mkdir(parents=True, exist_ok=True)
        local = model_dir / cfg.yolo_model
        if local.exists():
            self.model = YOLO(str(local))
        else:
            # ultralytics 会下载到当前目录，切到 models 目录让它缓存下来
            cwd = os.getcwd()
            os.chdir(model_dir)
            try:
                self.model = YOLO(cfg.yolo_model)
            finally:
                os.chdir(cwd)
        self.cfg = cfg

    def detect(self, img) -> list[tuple[tuple[int, int, int, int], float]]:
        res = self.model.predict(img, classes=[self.BIRD_CLASS], conf=self.cfg.det_conf,
                                 imgsz=self.cfg.det_imgsz, verbose=False, device="cpu")[0]
        out = []
        for b in res.boxes:
            x1, y1, x2, y2 = (int(v) for v in b.xyxy[0].tolist())
            if min(x2 - x1, y2 - y1) < 24:  # 太小的鸟识别不了
                continue
            out.append(((x1, y1, x2, y2), float(b.conf[0])))
        out.sort(key=lambda t: t[1], reverse=True)
        return drop_nested(out)[: self.cfg.max_birds]


def drop_nested(dets, ratio: float = 0.85):
    """同一只鸟常被框出“整只 + 头 + 尾巴”几个框：一个框大部分落在另一个框里，只留大的那个。"""
    def area(b):
        return max(0, b[2] - b[0]) * max(0, b[3] - b[1])
    keep = []
    for box, conf in sorted(dets, key=lambda d: -area(d[0])):
        nested = False
        for kb, _ in keep:
            ix = max(0, min(box[2], kb[2]) - max(box[0], kb[0]))
            iy = max(0, min(box[3], kb[3]) - max(box[1], kb[1]))
            if area(box) and ix * iy / area(box) >= ratio:
                nested = True
                break
        if not nested:
            keep.append((box, conf))
    return sorted(keep, key=lambda d: -d[1])


class Memory:
    """你改过或确认过的鸟：每只存一个特征向量和鸟种。识别时先和它们比相似度。"""

    def __init__(self, threshold: float = 0.80, k: int = 5):
        self.threshold, self.k = threshold, k
        self.emb = None
        self.sci: list[str] = []
        self.sig = ""

    def __len__(self):
        return len(self.sci)

    def load(self, state: "State", names: "BirdNames | None", model: str) -> "Memory":
        import numpy as np
        rows = state.db.execute("""SELECT c.path, c.idx, c.action, c.sci, f.emb, p.result
            FROM corrections c
            JOIN features f ON f.path = c.path AND f.idx = c.idx AND f.model = ?
            JOIN photos p ON p.path = c.path
            WHERE c.action IN ('set', 'confirm')""", (model,)).fetchall()
        embs, scis, sig = [], [], []
        for path, idx, action, sci, emb, result in rows:
            if action == "confirm":
                res = json.loads(result or "[]")
                if idx >= len(res) or not isinstance(res[idx], dict):
                    continue
                sci = res[idx].get("sci", "")
                if names:
                    sci = names.canonical(sci, res[idx].get("en", ""))
            elif names:
                sci = names.canonical(sci)
            if not sci or not emb:
                continue
            embs.append(np.frombuffer(emb, dtype=np.float16).astype(np.float32))
            scis.append(sci)
            sig.append(f"{path}|{idx}|{sci}")
        self.emb = np.stack(embs) if embs else None
        self.sci = scis
        self.sig = hashlib.md5("\n".join(sorted(sig)).encode()).hexdigest()[:12] if sig else "empty"
        return self

    def query(self, f):
        """返回 (各鸟种概率, 权重 w, 依据)。w 越大越相信你的样本；不像就是 0。"""
        import numpy as np
        if self.emb is None:
            return {}, 0.0, None
        sims = self.emb @ f
        k = min(self.k, len(sims))
        top = np.argpartition(-sims, k - 1)[:k]
        best = float(sims[top].max())
        w = 1.0 / (1.0 + math.exp(-(best - self.threshold) / 0.03))
        if w < 0.02:
            return {}, 0.0, None
        ex = np.exp((sims[top] - best) / 0.02)
        p: dict[str, float] = {}
        for j, e in zip(top, ex):
            p[self.sci[j]] = p.get(self.sci[j], 0.0) + float(e)
        tot = sum(p.values())
        p = {k2: v / tot for k2, v in p.items()}
        top_sci = max(p, key=p.get)
        n = sum(1 for j in top if self.sci[j] == top_sci and sims[j] >= self.threshold - 0.05)
        sim = max(float(sims[j]) for j in top if self.sci[j] == top_sci)
        return p, min(w, 0.95), {"sci": top_sci, "n": max(1, n), "sim": round(sim, 3), "w": round(min(w, 0.95), 2)}


class ScoringMixin:
    """把“模型自己的判断”“地区偏好”“你的样本”合成最终结果。

    子类提供：self.names、self.labels([[学名, 英文名], ...])、self.cfg、encode(crops)、text_probs(feats)。
    """

    memory: "Memory | None" = None
    last_feats = None
    _mask = None

    def region_mask(self):
        """哪些鸟种可选：名录里没有的（TreeOfLife 里的化石种、已灭绝的古鸟）排除；REGION=china 时国外鸟种降权。"""
        import numpy as np
        if self._mask is None:
            known = {sp[0] for sp in self.names.species}
            china = self.names.china
            china_only = self.cfg.region == "china"
            m = []
            for sci, en in self.labels:
                c = self.names.canonical(sci, en)
                if known and c not in known:
                    m.append(0.0)
                elif china_only and c not in china:
                    m.append(self.cfg.region_penalty)
                else:
                    m.append(1.0)
            self._mask = np.array(m, dtype="float32")
            if not self._mask.any():
                self._mask[:] = 1.0
        return self._mask

    def predict(self, crops) -> list[Prediction]:
        feats = self.encode(crops)
        self.last_feats = feats
        return self.predict_feats(feats)

    def predict_feats(self, feats) -> list[Prediction]:
        import numpy as np
        probs = self.text_probs(feats)
        mask = self.region_mask()
        if mask is not None:
            probs = probs * mask
            probs = probs / np.maximum(probs.sum(axis=1, keepdims=True), 1e-12)
        out = []
        for f, pr in zip(feats, probs):
            agg: dict[str, float] = {}
            en_of: dict[str, str] = {}
            for i in np.argsort(-pr)[:20]:
                sci, common = self.labels[i]
                c = self.names.canonical(sci, common) or sci
                agg[c] = agg.get(c, 0.0) + float(pr[i])
                en_of.setdefault(c, common)
            mem = None
            if self.memory is not None and len(self.memory):
                pm, w, info = self.memory.query(f)
                if w:
                    agg = {k: (1 - w) * v for k, v in agg.items()}
                    for k, v in pm.items():
                        agg[k] = agg.get(k, 0.0) + w * v
                    mem = info
            ranked = sorted(agg.items(), key=lambda kv: -kv[1])[:3]
            sci, score = ranked[0]
            alts = [(self.names.zh(s2, en_of.get(s2, "")) or en_of.get(s2, "") or s2, p2) for s2, p2 in ranked[1:]]
            out.append(Prediction(sci=sci, en=self.names.en(sci, en_of.get(sci, "")),
                                  zh=self.names.zh(sci, en_of.get(sci, "")), score=min(1.0, score),
                                  alternatives=alts, mem=mem if mem and mem["sci"] == sci else None))
        return out


class BioclipBirdClassifier(ScoringMixin):
    """BioCLIP 零样本分类，只在鸟纲(Aves)里选。

    第一次运行会下载 TreeOfLife 物种文本向量（较大），筛出鸟类后缓存到 DATA_DIR，
    以后启动只加载约 1 万种鸟的小文件。
    """

    MODELS = {
        "bioclip-2": ("hf-hub:imageomics/bioclip-2", "imageomics/TreeOfLife-200M"),
        "bioclip": ("hf-hub:imageomics/bioclip", "imageomics/TreeOfLife-10M"),
    }

    def __init__(self, cfg: Config, names: BirdNames):
        import numpy as np
        import open_clip
        import torch
        from torchvision import transforms

        if cfg.model not in self.MODELS:
            raise SystemExit(f"BIOCLIP_MODEL 只能是 {list(self.MODELS)}，当前是 {cfg.model}")
        model_str, tol_repo = self.MODELS[cfg.model]
        self.torch = torch
        self.names = names
        self.cfg = cfg

        # 手动下载的模型放在 DATA_DIR/models/<模型名>/（含 open_clip_config.json 和权重文件）
        local_dir = cfg.data_dir / "models" / cfg.model
        if (local_dir / "open_clip_config.json").exists():
            log.info("从本地加载 %s 模型：%s", cfg.model, local_dir)
            model_str = f"local-dir:{local_dir}"
        else:
            log.info("本地没有 %s，开始联网下载（约 1.7 GB，请耐心等待）…", local_dir)
        model, _ = open_clip.create_model_from_pretrained(model_str, device="cpu", return_transform=True)
        model.eval()
        self.model = model
        # 与 pybioclip 对 TreeOfLife 模型使用的预处理保持一致
        self.preprocess = transforms.Compose([
            transforms.ToTensor(),
            transforms.Resize((224, 224), antialias=True),
            transforms.Normalize(mean=(0.48145466, 0.4578275, 0.40821073),
                                 std=(0.26862954, 0.26130258, 0.27577711)),
        ])

        cache = cfg.data_dir / f"aves_{cfg.model}.npz"
        if not cache.exists():
            self._build_aves_cache(tol_repo, cache, cfg.data_dir / "models" / f"{cfg.model}-species")
        data = np.load(cache, allow_pickle=False)
        self.txt = torch.from_numpy(data["emb"].astype("float32"))  # (D, N)
        self.labels = json.loads(str(data["names"]))                 # [[sci, en], ...]
        log.info("鸟类物种库：%d 种", len(self.labels))

    @staticmethod
    def _build_aves_cache(repo: str, cache: Path, local_dir: Path):
        import numpy as np
        npy, js = local_dir / "txt_emb_species.npy", local_dir / "txt_emb_species.json"
        if npy.exists() and js.exists():
            log.info("从本地读取物种向量：%s，筛选鸟类中（几分钟）…", local_dir)
        else:
            from huggingface_hub import hf_hub_download
            log.info("本地没有 %s，联网下载 %s 物种向量（约 2.7 GB）…", local_dir, repo)
            npy = hf_hub_download(repo_id=repo, filename="embeddings/txt_emb_species.npy", repo_type="dataset")
            js = hf_hub_download(repo_id=repo, filename="embeddings/txt_emb_species.json", repo_type="dataset")
        with open(js, encoding="utf-8") as f:
            all_names = json.load(f)
        idx, labels = [], []
        for i, (taxa, common) in enumerate(all_names):
            # taxa = [kingdom, phylum, class, order, family, genus, species_epithet]
            if len(taxa) >= 7 and taxa[2] == "Aves" and taxa[5] and taxa[6]:
                idx.append(i)
                labels.append([f"{taxa[5]} {taxa[6]}", common or ""])
        if not idx:
            raise SystemExit(f"物种文件里没有找到鸟类，文件可能下错或没下完整：{js}")
        emb = np.load(npy, mmap_mode="r")
        if emb.shape[1] != len(all_names) and emb.shape[0] == len(all_names):
            emb = emb.T
        sub = np.ascontiguousarray(emb[:, idx]).astype("float16")
        tmp = cache.with_suffix(".tmp.npz")
        np.savez(tmp, emb=sub, names=np.array(json.dumps(labels, ensure_ascii=False)))
        tmp.replace(cache)
        log.info("已缓存 %d 种鸟到 %s。之后可以删掉 %s 和 DATA_DIR/hf 里的大文件省空间", len(idx), cache, local_dir)

    def encode(self, crops):
        """裁剪图 -> 归一化的图像特征 (n, D) float32。"""
        torch = self.torch
        with torch.no_grad():
            x = torch.stack([self.preprocess(c) for c in crops])
            f = torch.nn.functional.normalize(self.model.encode_image(x), dim=-1)
        return f.numpy().astype("float32")

    def text_probs(self, feats):
        """图像特征 -> 各鸟种的概率 (n, N)。"""
        torch = self.torch
        with torch.no_grad():
            f = torch.from_numpy(feats)
            logits = self.model.logit_scale.exp() * f @ self.txt
            return logits.softmax(dim=-1).numpy()


class Recognizer:
    def __init__(self, detector, classifier, model_name: str = ""):
        self.detector, self.classifier, self.model_name = detector, classifier, model_name
        self.last_feats = None

    def __call__(self, path: Path) -> list[Prediction]:
        self.last_feats = None
        img = open_image(path)
        dets = self.detector.detect(img)
        if not dets:
            return []
        crops = [crop_box(img, box) for box, _ in dets]
        preds = self.classifier.predict(crops)
        self.last_feats = getattr(self.classifier, "last_feats", None)
        for p, (box, conf) in zip(preds, dets):
            p.box, p.det_conf = box, conf
        return preds


# ---------------------------------------------------------------- state db

class State:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS photos(
            path TEXT PRIMARY KEY, mtime REAL, size INTEGER, status TEXT,
            result TEXT, links TEXT, processed_at REAL)""")
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(photos)")}
        self.db.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT)")
        # 手动修正的鸟种（用户数据，重新识别也保留）。action: set / confirm / remove
        self.db.execute("""CREATE TABLE IF NOT EXISTS corrections(
            path TEXT, idx INTEGER, action TEXT, sci TEXT, updated REAL, PRIMARY KEY(path, idx))""")
        # 手动设置的地点（用户数据，重新识别也保留）
        self.db.execute("""CREATE TABLE IF NOT EXISTS locations(
            path TEXT PRIMARY KEY, lat REAL, lon REAL, place TEXT, updated REAL)""")
        # 每只鸟的图像特征（学习用）
        self.db.execute("""CREATE TABLE IF NOT EXISTS features(
            path TEXT, idx INTEGER, model TEXT, emb BLOB, PRIMARY KEY(path, idx, model))""")
        for col, typ in (("lat", "REAL"), ("lon", "REAL"), ("taken", "TEXT"), ("meta", "INTEGER DEFAULT 0")):
            if col not in cols:
                self.db.execute(f"ALTER TABLE photos ADD COLUMN {col} {typ}")
        self.db.commit()

    def get(self, path: str):
        return self.db.execute("SELECT mtime,size,status,result,links,meta FROM photos WHERE path=?", (path,)).fetchone()

    def put(self, path, mtime, size, status, result, links, meta=None):
        lat, lon, taken = meta or (None, None, None)
        self.db.execute("""REPLACE INTO photos(path,mtime,size,status,result,links,processed_at,lat,lon,taken,meta)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        (path, mtime, size, status, json.dumps(result, ensure_ascii=False),
                         json.dumps(links, ensure_ascii=False), time.time(), lat, lon, taken, 1 if meta else 0))
        self.db.commit()

    def set_meta(self, path, meta):
        lat, lon, taken = meta
        self.db.execute("UPDATE photos SET lat=?,lon=?,taken=?,meta=1 WHERE path=?", (lat, lon, taken, path))
        self.db.commit()

    def all(self):
        return self.db.execute("SELECT path,status,result,links FROM photos").fetchall()

    def kv_get(self, k, default=""):
        r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return r[0] if r else default

    def kv_set(self, k, v):
        self.db.execute("REPLACE INTO kv VALUES(?,?)", (k, v))
        self.db.commit()

    def corrections(self, path) -> dict[int, tuple[str, str]]:
        return {i: (a, s) for i, a, s in self.db.execute(
            "SELECT idx, action, sci FROM corrections WHERE path=?", (path,))}

    def all_corrections(self) -> dict[str, dict[int, tuple[str, str]]]:
        out: dict[str, dict[int, tuple[str, str]]] = {}
        for p, i, a, s in self.db.execute("SELECT path, idx, action, sci FROM corrections"):
            out.setdefault(p, {})[i] = (a, s)
        return out

    def set_correction(self, path, idx, action, sci=""):
        if action == "reset":
            self.db.execute("DELETE FROM corrections WHERE path=? AND idx=?", (path, idx))
        else:
            self.db.execute("REPLACE INTO corrections VALUES(?,?,?,?,?)", (path, idx, action, sci, time.time()))
        self.db.commit()

    def put_features(self, path, feats, model):
        self.db.execute("DELETE FROM features WHERE path=? AND model=?", (path, model))
        if feats is not None:
            self.db.executemany("INSERT INTO features VALUES(?,?,?,?)",
                                [(path, i, model, f.astype("float16").tobytes()) for i, f in enumerate(feats)])
        self.db.commit()

    def delete(self, path):
        self.db.execute("DELETE FROM features WHERE path=?", (path,))
        self.db.execute("DELETE FROM corrections WHERE path=?", (path,))
        self.db.execute("DELETE FROM photos WHERE path=?", (path,))
        self.db.execute("DELETE FROM locations WHERE path=?", (path,))
        self.db.commit()


# ---------------------------------------------------------------- output

def safe_name(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", s).strip(" .")
    return s[:80] or "未知"


def species_folder(p: Prediction, cfg: Config) -> Path:
    if p.score < cfg.min_score:
        return cfg.output_dir / UNSURE_DIR
    return cfg.output_dir / safe_name(p.label)


_warned_hardlink = False


def link_into(src: Path, folder: Path, mode: str) -> str | None:
    global _warned_hardlink
    if mode == "none":
        return None
    folder.mkdir(parents=True, exist_ok=True)
    dst = folder / src.name
    if dst.exists() or dst.is_symlink():
        try:
            if dst.samefile(src):
                return str(dst)
        except OSError:
            pass
        h = hashlib.md5(str(src).encode()).hexdigest()[:6]
        dst = folder / f"{src.stem}_{h}{src.suffix}"
        if dst.exists() or dst.is_symlink():
            return str(dst)
    if mode == "hardlink":
        try:
            os.link(src, dst)
            return str(dst)
        except OSError as e:
            if not _warned_hardlink:
                log.warning("硬链接失败（%s），改用符号链接。照片目录和输出目录需在同一个挂载点下才能硬链接。", e)
                _warned_hardlink = True
            mode = "symlink"
    if mode == "symlink":
        os.symlink(src, dst)
    elif mode == "copy":
        import shutil
        shutil.copy2(src, dst)
    return str(dst)


def remove_links(links: list[str]):
    for l in links or []:
        p = Path(l)
        try:
            if p.is_symlink() or p.exists():
                p.unlink()
            if p.parent.exists() and not any(p.parent.iterdir()):
                p.parent.rmdir()
        except OSError as e:
            log.warning("删除 %s 失败：%s", p, e)


def effective_birds(result: list[dict], corr: dict[int, tuple[str, str]], names: "BirdNames | None") -> list[dict]:
    """AI 识别结果 + 手动修正 = 最终结果。每项多出 i(第几只)、c(修正方式)、orig(原 AI 结果)。"""
    out = []
    for i, b in enumerate(result or []):
        if not isinstance(b, dict):
            continue
        b = dict(b, i=i)
        if names:  # 统一成现行学名，中文名按当前鸟名表（郑四优先）
            b["sci"] = names.canonical(b.get("sci", ""), b.get("en", ""))
            b["zh"] = names.zh(b["sci"], b.get("en", "")) or b.get("zh", "")
            b["en"] = names.en(b["sci"], b.get("en", ""))
        action, sci = corr.get(i, ("", ""))
        if action == "remove":
            continue
        if action in ("set", "confirm"):
            b["orig"] = [b.get("zh") or b.get("en") or b.get("sci", ""), b.get("score", 0)]
            b["c"] = action
            if action == "set" and sci:
                b["sci"] = sci
                b["zh"] = names.zh(sci) if names else ""
                b["en"] = names.en(sci) if names else ""
            b["score"] = 1.0
        out.append(b)
    return out


def _as_pred(d: dict) -> Prediction:
    return Prediction(sci=d.get("sci", ""), en=d.get("en", ""), zh=d.get("zh", ""), score=d.get("score", 0),
                      box=tuple(d.get("box", (0, 0, 0, 0))), det_conf=d.get("det_conf", 0),
                      alternatives=[tuple(a) for a in d.get("alternatives", [])])


def refresh_outputs(state: "State", cfg: Config, names: "BirdNames", path: str,
                    old_corr: dict[int, tuple[str, str]], old_result: list | None = None) -> None:
    """修正鸟种（或重新判断）后，重新整理这张照片的鸟种文件夹链接和关键词。"""
    row = state.get(path)
    if not row:
        return
    result = json.loads(row[3] or "[]")
    old = [_as_pred(b) for b in effective_birds(old_result if old_result is not None else result, old_corr, names)]
    new = [_as_pred(b) for b in effective_birds(result, state.corrections(path), names)]
    p = Path(path)
    remove_links(json.loads(row[4] or "[]"))
    links = []
    if p.exists():
        old_kw, new_kw = keywords_for(old, cfg), keywords_for(new, cfg)
        write_metadata(p, new_kw, cfg.write_metadata, remove=[k for k in old_kw if k not in new_kw])
        folders = []
        for b in new:
            f = species_folder(b, cfg)
            if f not in folders:
                folders.append(f)
        for f in folders:
            l = link_into(p, f, cfg.link_mode)
            if l:
                links.append(l)
        st = p.stat()
        state.db.execute("UPDATE photos SET mtime=?, size=?, links=? WHERE path=?",
                         (st.st_mtime, st.st_size, json.dumps(links, ensure_ascii=False), path))
        state.db.commit()


def relink_all(state: "State", cfg: Config, names: "BirdNames") -> int:
    """鸟名表更新后（比如换成郑四名称），按新名字重建所有鸟种文件夹和关键词。"""
    corr_all = state.all_corrections()
    n = 0
    for path, status, result, links in state.all():
        if status != "bird":
            continue
        result = json.loads(result or "[]")
        corr = corr_all.get(path, {})
        old = [_as_pred(b) for b in effective_birds(result, corr, None)]
        new_dicts = effective_birds(result, corr, names)
        new = [_as_pred(b) for b in new_dicts]
        p = Path(path)
        remove_links(json.loads(links or "[]"))
        new_links = []
        if p.exists():
            old_kw, new_kw = keywords_for(old, cfg), keywords_for(new, cfg)
            if old_kw != new_kw:
                write_metadata(p, new_kw, cfg.write_metadata, remove=[k for k in old_kw if k not in new_kw])
            folders = []
            for b in new:
                f = species_folder(b, cfg)
                if f not in folders:
                    folders.append(f)
            for f in folders:
                l = link_into(p, f, cfg.link_mode)
                if l:
                    new_links.append(l)
            st = p.stat()
            # 结果里也存上新名字，下次对比关键词用
            raw = []
            for i, b in enumerate(result):
                nb = next((d for d in new_dicts if d["i"] == i and not d.get("c")), None)
                if nb and isinstance(b, dict):
                    b = dict(b, sci=nb["sci"], zh=nb["zh"], en=nb["en"])
                raw.append(b)
            state.db.execute("UPDATE photos SET mtime=?, size=?, links=?, result=? WHERE path=?",
                             (st.st_mtime, st.st_size, json.dumps(new_links, ensure_ascii=False),
                              json.dumps(raw, ensure_ascii=False), path))
        n += 1
        if n % 200 == 0:
            state.db.commit()
    state.db.commit()
    return n


def keywords_for(preds: list[Prediction], cfg: Config) -> list[str]:
    if not preds:
        return []
    kw = ["鸟"]
    for p in preds:
        if p.score < cfg.min_score:
            kw.append("鸟种待确认")
            continue
        for k in (p.zh, p.en, p.sci):
            if k and k not in kw:
                kw.append(k)
    return kw


def write_metadata(path: Path, keywords: list[str], mode: str, remove: list[str] = ()) -> None:
    if mode == "none" or (not keywords and not remove):
        return
    args = ["-charset", "filename=utf8", "-codedcharacterset=utf8", "-m", "-P"]
    for k in remove:  # 修正鸟种时去掉旧的鸟名
        args += [f"-XMP-dc:Subject-={k}", f"-IPTC:Keywords-={k}"]
    for k in keywords:  # 先删再加，避免重复
        args += [f"-XMP-dc:Subject-={k}", f"-XMP-dc:Subject+={k}",
                 f"-IPTC:Keywords-={k}", f"-IPTC:Keywords+={k}"]
    if mode == "embed":
        # in_place：保持同一个文件(inode)，不破坏硬链接
        args += ["-overwrite_original_in_place", str(path)]
    elif mode == "sidecar":
        xmp = path.with_suffix(".xmp")
        args = [a for a in args if not a.startswith(("-IPTC", "-codedcharacterset"))]
        if xmp.exists():
            args += ["-overwrite_original", str(xmp)]
        elif keywords:
            args += ["-o", str(xmp), str(path)]
        else:
            return
    else:
        raise SystemExit(f"WRITE_METADATA 只能是 none/embed/sidecar，当前是 {mode}")
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".args", delete=False) as f:
        f.write("\n".join(args) + "\n")
        argfile = f.name
    try:
        r = subprocess.run(["exiftool", "-@", argfile], capture_output=True, text=True)
        if r.returncode != 0:
            log.warning("写入关键词失败 %s：%s", path, (r.stderr or r.stdout).strip())
    finally:
        os.unlink(argfile)


def write_report(state: State, cfg: Config, names: "BirdNames | None" = None):
    rows = []
    corr = state.all_corrections()
    for path, status, result, _ in state.all():
        if status != "bird":
            continue
        for p in effective_birds(json.loads(result or "[]"), corr.get(path, {}), names):
            note = {"set": "手动修改", "confirm": "已确认"}.get(p.get("c", ""), "")
            if note == "手动修改":
                note += f"（AI：{p['orig'][0]}）"
            rows.append([p.get("zh", ""), p.get("en", ""), p.get("sci", ""), f'{p["score"]:.2f}',
                         "是" if p["score"] < cfg.min_score else "", note, path,
                         " / ".join(f"{n} {s:.2f}" for n, s in p.get("alternatives", []))])
    rows.sort(key=lambda r: (r[0] or r[1], r[6]))
    cfg.output_dir.mkdir(parents=True, exist_ok=True)
    with open(cfg.output_dir / REPORT_NAME, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["中文名", "英文名", "学名", "置信度", "待确认", "修正", "照片", "其他可能"])
        w.writerows(rows)


# ---------------------------------------------------------------- scan

def iter_photos(cfg: Config):
    out = cfg.output_dir.resolve()
    for root in cfg.photo_dirs:
        if not root.exists():
            log.warning("照片目录不存在：%s", root)
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dp = Path(dirpath)
            dirnames[:] = [d for d in dirnames
                           if not d.startswith(".") and d not in cfg.exclude
                           and (dp / d).resolve() != out]
            for fn in filenames:
                if fn.startswith("."):
                    continue
                if Path(fn).suffix.lower() in IMAGE_EXTS:
                    yield dp / fn


def scan(cfg: Config, state: State, recognize, limit: int = 0, names: "BirdNames | None" = None) -> dict:
    stats = {"seen": 0, "new": 0, "birds": 0, "errors": 0, "removed": 0}
    seen = set()
    t0 = time.time()
    for path in iter_photos(cfg):
        key = str(path)
        seen.add(key)
        stats["seen"] += 1
        try:
            st = path.stat()
        except OSError:
            continue
        row = state.get(key)
        if row and abs(row[0] - st.st_mtime) < 1e-3 and row[1] == st.st_size:
            if row[2] == "bird" and not row[5]:  # 旧版本识别的照片，补读 GPS/时间
                state.set_meta(key, read_photo_meta(path))
            continue
        if limit and stats["new"] >= limit:
            continue
        stats["new"] += 1
        if row:  # 文件变了，重新识别
            remove_links(json.loads(row[4] or "[]"))
        try:
            preds = recognize(path)
        except Exception as e:  # 坏图、不支持的格式等
            log.warning("处理失败 %s：%s", path, e)
            stats["errors"] += 1
            state.put(key, st.st_mtime, st.st_size, "error", [str(e)], [])
            continue
        links = []
        if preds:
            stats["birds"] += 1
            corr = state.corrections(key)
            eff = [_as_pred(b) for b in effective_birds([p.to_dict() for p in preds], corr, names)] \
                if (corr or names) else preds
            folders = []
            for p in eff:
                f = species_folder(p, cfg)
                if f not in folders:
                    folders.append(f)
            write_metadata(path, keywords_for(eff, cfg), cfg.write_metadata)
            st = path.stat()  # 写入关键词后大小会变
            for f in folders:
                l = link_into(path, f, cfg.link_mode)
                if l:
                    links.append(l)
            log.info("🐦 %s → %s", path, "、".join(f"{p.label}({p.score:.0%})" for p in preds))
        state.put(key, st.st_mtime, st.st_size, "bird" if preds else "none",
                  [p.to_dict() for p in preds], links, read_photo_meta(path) if preds else None)
        model = getattr(recognize, "model_name", "")
        if model:
            feats = getattr(recognize, "last_feats", None)
            state.put_features(key, feats if preds else None, model)
        if stats["new"] % 50 == 0:
            rate = stats["new"] / max(1e-6, time.time() - t0)
            log.info("进度：已处理 %d 张新照片（%.1f 张/秒），其中有鸟 %d 张", stats["new"], rate, stats["birds"])

    # 照片被删除 -> 清理对应的鸟种文件夹链接
    if not limit:
        for path, _, _, links in state.all():
            if path not in seen and not Path(path).exists():
                remove_links(json.loads(links or "[]"))
                state.delete(path)
                stats["removed"] += 1
    write_report(state, cfg, names)
    return stats


# ---------------------------------------------------------------- learning

def _pred_changed(cfg: Config, names: "BirdNames", old: dict, new: dict) -> tuple[bool, bool]:
    """(结果有变化, 鸟种文件夹/关键词需要更新)"""
    old_sci = names.canonical(old.get("sci", ""), old.get("en", "")) if names else old.get("sci", "")
    label = new["sci"] != old_sci or (new["score"] >= cfg.min_score) != (old.get("score", 0) >= cfg.min_score)
    changed = label or abs(new["score"] - old.get("score", 0)) > 0.01 or new.get("mem") != old.get("mem") \
        or new.get("alternatives") != old.get("alternatives")
    return changed, label


def rescore(state: State, cfg: Config, names: "BirdNames", clf, model: str, targets: set | None = None) -> int:
    """用存好的特征重新判断（不用重新跑检测），手动改过的鸟不动。返回鸟种有变化的照片数。"""
    import numpy as np
    corr_all = state.all_corrections()
    items = []
    for path, idx, emb in state.db.execute(
            """SELECT f.path, f.idx, f.emb FROM features f JOIN photos p ON p.path = f.path
               WHERE f.model = ? AND p.status = 'bird'""", (model,)).fetchall():
        if targets is not None and path not in targets:
            continue
        if idx in corr_all.get(path, {}):
            continue
        items.append((path, idx, emb))
    new: dict[tuple[str, int], Prediction] = {}
    for k in range(0, len(items), 256):
        chunk = items[k:k + 256]
        feats = np.stack([np.frombuffer(e, dtype=np.float16).astype(np.float32) for _, _, e in chunk])
        for (path, idx, _), p in zip(chunk, clf.predict_feats(feats)):
            new[(path, idx)] = p
    by_path: dict[str, list[int]] = {}
    for path, idx in new:
        by_path.setdefault(path, []).append(idx)
    relabeled = 0
    for path, idxs in by_path.items():
        row = state.get(path)
        if not row:
            continue
        result = json.loads(row[3] or "[]")
        old_result = [dict(b) if isinstance(b, dict) else b for b in result]
        dirty = need_links = False
        for idx in idxs:
            if idx >= len(result) or not isinstance(result[idx], dict):
                continue
            b = result[idx]
            nd = new[(path, idx)].to_dict()
            nd["box"], nd["det_conf"] = b.get("box", nd["box"]), b.get("det_conf", nd["det_conf"])
            changed, label = _pred_changed(cfg, names, b, nd)
            if changed:
                if label:
                    log.info("🧠 重新判断 %s：%s(%.0f%%) → %s(%.0f%%)", path,
                             b.get("zh") or b.get("sci"), b.get("score", 0) * 100, nd["zh"] or nd["sci"],
                             nd["score"] * 100)
                result[idx] = nd
                dirty = True
                need_links = need_links or label
        if not dirty:
            continue
        state.db.execute("UPDATE photos SET result=? WHERE path=?", (json.dumps(result, ensure_ascii=False), path))
        state.db.commit()
        if need_links:
            relabeled += 1
            try:
                refresh_outputs(state, cfg, names, path, corr_all.get(path, {}), old_result=old_result)
            except Exception as e:
                log.warning("更新鸟种文件夹/关键词失败 %s：%s", path, e)
    state.kv_set("results_gen", str(time.time()))
    return relabeled


def learn_cycle(state: State, cfg: Config, names: "BirdNames", recog, stop: threading.Event | None = None,
                backfill: bool = True) -> dict:
    """学习：给你改过的鸟算特征 -> 更新样本库 ->（可选）给其他旧照片补特征 -> 重新判断。"""
    clf = getattr(recog, "classifier", None)
    model = getattr(recog, "model_name", "")
    if not cfg.learn or clf is None or not hasattr(clf, "predict_feats") or not model:
        return {}

    def missing(only_examples: bool):
        q = """SELECT p.path, p.result FROM photos p WHERE p.status = 'bird'
               AND NOT EXISTS (SELECT 1 FROM features f WHERE f.path = p.path AND f.model = ?)"""
        if only_examples:
            q += " AND EXISTS (SELECT 1 FROM corrections c WHERE c.path = p.path AND c.action IN ('set','confirm'))"
        return state.db.execute(q, (model,)).fetchall()

    def fill(rows, label):
        done, t0 = [], time.time()
        if rows and label:
            log.info("🧠 %s：%d 张照片要补算特征（每只鸟约 1–2 秒）", label, len(rows))
        for path, result in rows:
            if stop is not None and stop.is_set():
                log.info("🧠 收到新的修正，先暂停补算，稍后继续")
                break
            try:
                img = open_image(Path(path))
                res = [b for b in json.loads(result or "[]") if isinstance(b, dict)]
                crops = [crop_box(img, tuple(b.get("box") or (0, 0, img.width, img.height))) for b in res]
                feats = clf.encode(crops) if crops else None
            except Exception as e:
                log.warning("补算特征失败 %s：%s", path, e)
                continue
            if feats is None:
                continue
            state.put_features(path, feats, model)
            done.append(path)
            if label and len(done) % 100 == 0:
                log.info("🧠 已补算 %d/%d 张（%.1f 张/秒）", len(done), len(rows), len(done) / (time.time() - t0))
        return done

    fill(missing(True), "")
    memory = Memory(cfg.learn_threshold).load(state, names, model)
    clf.memory = memory
    sig = f"v2|{memory.sig}|{cfg.region}|{cfg.region_penalty}|{cfg.learn_threshold}|{names.digest}"
    out = {"examples": len(memory), "relabeled": 0, "backfilled": 0}
    if state.kv_get("learn_sig") != sig:
        if len(memory):
            log.info("🧠 学习了你改过/确认过的 %d 只鸟，重新判断其他照片…", len(memory))
        out["relabeled"] += rescore(state, cfg, names, clf, model)
        state.kv_set("learn_sig", sig)
    if backfill:
        done = fill(missing(False), "给以前识别的照片补算特征，补完后它们也能参考你的修正")
        out["backfilled"] = len(done)
        if done:
            out["relabeled"] += rescore(state, cfg, names, clf, model, set(done))
    if out["relabeled"]:
        log.info("🧠 重新判断后，%d 张照片的鸟种有变化", out["relabeled"])
        write_report(state, cfg, names)
    return out


# ---------------------------------------------------------------- main

def build_recognizer(cfg: Config):
    import torch
    torch.set_num_threads(max(1, cfg.threads))
    names = BirdNames(cfg.names_file)
    return Recognizer(YoloBirdDetector(cfg), BioclipBirdClassifier(cfg, names), cfg.model)


def main(argv=None):
    ap = argparse.ArgumentParser(description="birdtag 鸟类识别")
    ap.add_argument("--once", action="store_true", help="只扫描一次就退出")
    ap.add_argument("--limit", type=int, default=0, help="最多处理多少张新照片（试用）")
    ap.add_argument("--test", metavar="IMAGE", help="只识别一张照片并打印结果，不写任何东西")
    ap.add_argument("--rescan", action="store_true", help="清空记录，全部重新识别")
    ap.add_argument("--web-only", action="store_true", help="只开网页，不识别")
    a = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%m-%d %H:%M:%S")
    cfg = Config.from_env()
    os.environ.setdefault("HF_HOME", str(cfg.data_dir / "hf"))
    os.environ.setdefault("YOLO_CONFIG_DIR", str(cfg.data_dir / "ultralytics"))
    cfg.data_dir.mkdir(parents=True, exist_ok=True)

    names = BirdNames(cfg.names_file)
    port = int(env("WEB_PORT", "8090"))
    wake = threading.Event()  # 网页上改了鸟种 -> 叫醒主循环去学习
    if port and not a.test:
        import web
        web.start(cfg, names, port, block=a.web_only, wake=wake)
        if a.web_only:
            return

    recognize = build_recognizer(cfg)

    if a.test:
        preds = recognize(Path(a.test))
        if not preds:
            print("没有检测到鸟")
        for p in preds:
            print(json.dumps(p.to_dict(), ensure_ascii=False))
        return

    state = State(cfg.data_dir / "birdtag.db")
    if names.digest and state.kv_get("names_digest") != names.digest:
        if state.kv_get("names_digest") or state.db.execute("SELECT 1 FROM photos LIMIT 1").fetchone():
            log.info("鸟名表有更新，按新名字整理鸟种文件夹…")
            n = relink_all(state, cfg, names)
            write_report(state, cfg, names)
            log.info("已按新名字整理 %d 张照片", n)
        state.kv_set("names_digest", names.digest)
    if a.rescan:
        for _, _, _, links in state.all():
            remove_links(json.loads(links or "[]"))
        state.db.execute("DELETE FROM photos")
        state.db.commit()

    while True:
        wake.clear()
        learn_cycle(state, cfg, names, recognize, wake, backfill=False)
        log.info("开始扫描：%s", ", ".join(map(str, cfg.photo_dirs)))
        s = scan(cfg, state, recognize, a.limit, names)
        log.info("扫描完成：照片 %d 张，新处理 %d 张，有鸟 %d 张，失败 %d 张，清理已删除 %d 张。结果见 %s",
                 s["seen"], s["new"], s["birds"], s["errors"], s["removed"], cfg.output_dir / REPORT_NAME)
        if a.once or a.limit:
            break
        learn_cycle(state, cfg, names, recognize, wake, backfill=True)
        if cfg.scan_interval <= 0:
            break
        if wake.wait(cfg.scan_interval * 60):
            # 网页上有修正：等你停手 20 秒再学习，连续改很多张时只学一次
            while True:
                wake.clear()
                if not wake.wait(20):
                    break
            log.info("🧠 收到网页上的修正，开始学习")


if __name__ == "__main__":
    main()
