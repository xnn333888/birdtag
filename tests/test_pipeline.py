"""端到端测试：用假的检测/识别模型跑通扫描、整理、修正、地点、网页接口。

不需要 PyTorch 和模型文件，只需要 Pillow、NumPy 和 exiftool：
    python tests/test_pipeline.py        # 或 pytest tests/
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

import birdtag as bt  # noqa: E402
from PIL import Image  # noqa: E402

NAMES = bt.BirdNames(ROOT / "data" / "bird_names.tsv")
HAS_EXIFTOOL = shutil.which("exiftool") is not None

# 文件名 -> (学名, 英文名, 置信度)；None 表示没有鸟
TRUTH = {
    "bulbul.png": ("Pycnonotus sinensis", "Light-vented Bulbul", 0.9),
    "kingfisher.png": ("Alcedo atthis", "Common Kingfisher", 0.8),
    "dove_old_name.png": ("Streptopelia chinensis", "Spotted Dove", 0.7),   # 旧学名
    "pheasant.png": ("Phasianus colchicus", "Common Pheasant", 0.6),
    "blurry.png": ("Parus minor", "Japanese Tit", 0.1),                     # 低置信度
    "landscape.png": None,
}


class FakeRecognizer:
    def __call__(self, path):
        bt.open_image(path)          # 和真实流程一样先打开图片（坏图会报错）
        t = TRUTH.get(path.name)
        if not t:
            return []
        sci, en, score = t
        return [bt.Prediction(sci=sci, en=NAMES.en(sci, en), zh=NAMES.zh(sci, en), score=score,
                              box=(10, 10, 120, 100), det_conf=0.8, alternatives=[("麻雀", 0.05)])]


def make_library(root: Path):
    photos = root / "vol" / "Photos"
    (photos / "2026").mkdir(parents=True)
    (photos / "@eaDir").mkdir()
    for i, name in enumerate(TRUTH):
        Image.new("RGB", (320, 240), (40 * i % 255, 120, 90)).save(photos / "2026" / name)
    Image.new("RGB", (64, 64)).save(photos / "@eaDir" / "bulbul.png")   # 缩略图目录，应跳过
    (photos / "2026" / "broken.jpg").write_bytes(b"not an image")
    return photos


def make_cfg(root: Path, photos: Path, write_metadata="none"):
    return bt.Config(photo_dirs=[photos], output_dir=root / "vol" / "鸟类图鉴", data_dir=root / "data",
                     names_file=ROOT / "data" / "bird_names.tsv", write_metadata=write_metadata)


def folders(cfg):
    return sorted(p.name for p in cfg.output_dir.iterdir() if p.is_dir())


# ---------------------------------------------------------------- names

def test_names():
    assert NAMES.zh("Pycnonotus sinensis") == "白头鹎"
    assert NAMES.zh("Phasianus colchicus") == "环颈雉"            # 郑四名称
    assert NAMES.zh("Pica serica") == "喜鹊"
    assert NAMES.zh("Parus minor") == "大山雀"
    assert NAMES.canonical("Streptopelia chinensis", "Spotted Dove") == "Spilopelia chinensis"
    assert NAMES.canonical("Ixobrychus minutus") == "Botaurus minutus"   # 郑四学名 -> AviList
    assert NAMES.taxon("Alcedo atthis")[:2] == ("佛法僧目", "翠鸟科")
    assert NAMES.lookup("白头鹎") == "Pycnonotus sinensis"
    hits = NAMES.search("喜鹊")
    assert hits[0]["zh"] == "喜鹊" and hits[0]["china"]


# ---------------------------------------------------------------- scan / folders / corrections

def test_scan_and_corrections():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        photos = make_library(root)
        mode = "embed" if HAS_EXIFTOOL else "none"
        cfg = make_cfg(root, photos, mode)
        state = bt.State(cfg.data_dir / "birdtag.db")

        s = bt.scan(cfg, state, FakeRecognizer(), names=NAMES)
        assert s == {"seen": 7, "new": 7, "birds": 5, "errors": 1, "removed": 0}, s
        assert folders(cfg) == sorted(["_待确认", "普通翠鸟", "珠颈斑鸠", "环颈雉", "白头鹎"]), folders(cfg)
        bulbul = photos / "2026" / "bulbul.png"
        assert os.stat(bulbul).st_nlink == 2                          # 硬链接
        if HAS_EXIFTOOL:
            kw = subprocess.run(["exiftool", "-s3", "-Subject", str(bulbul)], capture_output=True, text=True).stdout
            assert "白头鹎" in kw

        # 第二次扫描什么都不做
        assert bt.scan(cfg, state, FakeRecognizer(), names=NAMES)["new"] == 0

        # 改鸟种：白头鹎 -> 普通翠鸟
        old = state.corrections(str(bulbul))
        state.set_correction(str(bulbul), 0, "set", "Alcedo atthis")
        bt.refresh_outputs(state, cfg, NAMES, str(bulbul), old)
        assert "白头鹎" not in folders(cfg)
        assert (cfg.output_dir / "普通翠鸟" / "bulbul.png").exists()
        if HAS_EXIFTOOL:
            kw = subprocess.run(["exiftool", "-s3", "-Subject", str(bulbul)], capture_output=True, text=True).stdout
            assert "普通翠鸟" in kw and "白头鹎" not in kw, kw

        # 确认低置信度结果 -> 移出 _待确认
        blurry = str(photos / "2026" / "blurry.png")
        state.set_correction(blurry, 0, "confirm")
        bt.refresh_outputs(state, cfg, NAMES, blurry, {})
        assert "_待确认" not in folders(cfg) and "大山雀" in folders(cfg)

        # 修正后再扫描，不会重新识别
        assert bt.scan(cfg, state, FakeRecognizer(), names=NAMES)["new"] == 0

        # 报告
        bt.write_report(state, cfg, NAMES)
        report = (cfg.output_dir / bt.REPORT_NAME).read_text(encoding="utf-8-sig")
        assert "手动修改（AI：白头鹎）" in report

        # 删除照片 -> 清理
        (photos / "2026" / "pheasant.png").unlink()
        assert bt.scan(cfg, state, FakeRecognizer(), names=NAMES)["removed"] == 1
        assert "环颈雉" not in folders(cfg)


def test_relink_after_name_change():
    """旧鸟名表下识别的结果，换成新鸟名表后文件夹自动改名（雉鸡 -> 环颈雉）。"""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        photos = make_library(root)
        cfg = make_cfg(root, photos)
        state = bt.State(cfg.data_dir / "birdtag.db")
        old_names = bt.BirdNames(ROOT / "tools" / "bird_names_avilist.tsv")

        class OldRec(FakeRecognizer):
            def __call__(self, path):
                return [bt.Prediction(sci=p.sci, en=p.en, zh=old_names.zh(p.sci, p.en), score=p.score, box=p.box)
                        for p in super().__call__(path)]

        bt.scan(cfg, state, OldRec(), names=old_names)
        assert "雉鸡" in folders(cfg)
        bt.relink_all(state, cfg, NAMES)
        assert "雉鸡" not in folders(cfg) and "环颈雉" in folders(cfg)


# ---------------------------------------------------------------- exif

def test_read_photo_meta():
    if not HAS_EXIFTOOL:
        return
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "gps.jpg"
        Image.new("RGB", (32, 32)).save(f)
        subprocess.run(["exiftool", "-q", "-overwrite_original", "-DateTimeOriginal=2025:05:01 07:30:00",
                        "-GPSLatitude=39.99", "-GPSLatitudeRef=N", "-GPSLongitude=116.27", "-GPSLongitudeRef=E",
                        str(f)], check=True)
        lat, lon, taken = bt.read_photo_meta(f)
        assert abs(lat - 39.99) < 1e-4 and abs(lon - 116.27) < 1e-4 and taken == "2025-05-01 07:30:00"


# ---------------------------------------------------------------- web

def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _req(url, data=None, headers=None):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_web_api():
    import web
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        photos = make_library(root)
        cfg = make_cfg(root, photos)
        state = bt.State(cfg.data_dir / "birdtag.db")
        bt.scan(cfg, state, FakeRecognizer(), names=NAMES)

        port = _free_port()
        httpd = web.start(cfg, NAMES, port)
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(50):
                try:
                    _req(base + "/")
                    break
                except OSError:
                    time.sleep(0.1)
            code, body = _req(base + "/api/data")
            data = json.loads(body)
            assert code == 200 and data["stats"]["species"] == 4, data["stats"]   # 低置信度不算
            ids = {p["name"]: p["id"] for p in data["photos"]}

            # 地点
            code, _ = _req(base + "/api/location", {"ids": [ids["bulbul.png"]], "lat": 40.0, "lon": 116.4,
                                                    "place": "奥林匹克森林公园"})
            assert code == 403                                        # 没有防跨站请求头
            code, body = _req(base + "/api/location", {"ids": [ids["bulbul.png"]], "lat": 40.0, "lon": 116.4,
                                                       "place": "奥林匹克森林公园"}, {"X-Birdtag": "1"})
            assert code == 200, body
            data = json.loads(_req(base + "/api/data")[1])
            assert data["places"][0]["name"] == "奥林匹克森林公园"

            # 改鸟种 + 不是鸟
            code, body = _req(base + "/api/correct", {"items": [[ids["kingfisher.png"], 0]], "action": "set",
                                                      "sci": "白头鹎"}, {"X-Birdtag": "1"})
            assert code == 200, body
            code, _ = _req(base + "/api/correct", {"items": [[ids["pheasant.png"], 0]], "action": "remove"},
                           {"X-Birdtag": "1"})
            assert code == 200
            data = json.loads(_req(base + "/api/data")[1])
            names_now = {s["zh"]: s["photos"] for s in data["species"]}
            assert names_now.get("白头鹎") == 2 and "环颈雉" not in names_now, names_now

            # 搜索、缩略图、静态文件
            assert json.loads(_req(base + "/api/names?q=" + urllib.parse.quote("翠鸟"))[1])
            assert _req(base + f"/thumb/{ids['bulbul.png']}/0")[0] == 200
            assert _req(base + "/static/app.js")[0] == 200
            assert _req(base + "/static/../web.py")[0] == 404
        finally:
            httpd.shutdown()


# ---------------------------------------------------------------- learning

class FakeDetector:
    def detect(self, img):
        return [((0, 0, img.width, img.height), 0.9)]


class FakeFeatureClassifier(bt.ScoringMixin):
    """特征 = 裁剪图的平均颜色；模型自己总是认为是白头鹎（模拟“认错”）。"""

    def __init__(self, cfg):
        import numpy as np
        self.np, self.cfg, self.names = np, cfg, NAMES
        self.labels = [["Pycnonotus sinensis", "Light-vented Bulbul"],
                       ["Alcedo atthis", "Common Kingfisher"],
                       ["Pycnonotus barbatus", "Common Bulbul"]]       # 非洲鸟，中国没有

    def encode(self, crops):
        np = self.np
        f = np.array([np.asarray(c.convert("RGB"), dtype="float32").reshape(-1, 3).mean(0) for c in crops])
        return (f / np.linalg.norm(f, axis=1, keepdims=True)).astype("float32")

    def text_probs(self, feats):
        return self.np.tile(self.np.array([0.55, 0.05, 0.40], dtype="float32"), (len(feats), 1))


def test_learning():
    import threading
    import web
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        photos = root / "vol" / "Photos"
        photos.mkdir(parents=True)
        colors = {"red1.png": (200, 30, 30), "red2.png": (190, 40, 35), "red3.png": (210, 25, 40),
                  "blue1.png": (30, 40, 200)}
        for n, c in colors.items():
            Image.new("RGB", (64, 64), c).save(photos / n)
        cfg = make_cfg(root, photos)
        st = bt.State(cfg.data_dir / "birdtag.db")
        clf = FakeFeatureClassifier(cfg)
        rec = bt.Recognizer(FakeDetector(), clf, "fake")
        bt.learn_cycle(st, cfg, NAMES, rec, backfill=False)
        bt.scan(cfg, st, rec, names=NAMES)
        assert folders(cfg) == ["白头鹎"], folders(cfg)
        assert st.db.execute("SELECT COUNT(DISTINCT path) FROM features").fetchone()[0] == 4

        # 网页上把 red1 改成普通翠鸟 -> 叫醒主循环
        wake = threading.Event()
        site = web.Site(cfg, NAMES, wake)
        rid = st.db.execute("SELECT rowid FROM photos WHERE path LIKE '%red1.png'").fetchone()[0]
        site.correct([[rid, 0]], "set", "Alcedo atthis")
        assert wake.is_set()

        def clear(ev):  # 主循环每轮开始时会清掉“叫醒”标记
            ev.clear()
            return ev

        out = bt.learn_cycle(st, cfg, NAMES, rec, clear(wake), backfill=True)
        assert out["examples"] == 1 and out["relabeled"] == 2, out
        def label(name):
            r = json.loads(st.db.execute("SELECT result FROM photos WHERE path LIKE ?", (f"%{name}",)).fetchone()[0])
            return r[0]["zh"], r[0].get("mem")
        assert label("red2.png")[0] == "普通翠鸟" and label("red2.png")[1]["n"] == 1, label("red2.png")
        assert label("red3.png")[0] == "普通翠鸟"
        assert label("blue1.png") == ("白头鹎", None), label("blue1.png")   # 不像的不受影响
        assert sorted(p.name for p in (cfg.output_dir / "普通翠鸟").iterdir()) == ["red1.png", "red2.png", "red3.png"]
        assert [p.name for p in (cfg.output_dir / "白头鹎").iterdir()] == ["blue1.png"]
        data = json.loads(site.data_json())
        assert data["stats"]["learned"] == 1 and data["stats"]["relearned"] == 2, data["stats"]

        # 没有新修正时再跑一次：不重复判断
        assert bt.learn_cycle(st, cfg, NAMES, rec, clear(wake))["relabeled"] == 0

        # 撤销修正 -> 忘掉这个样本，相似照片恢复原判断
        site.correct([[rid, 0]], "reset", "")
        out = bt.learn_cycle(st, cfg, NAMES, rec, clear(wake))
        assert out["examples"] == 0 and label("red2.png") == ("白头鹎", None), (out, label("red2.png"))
        assert folders(cfg) == ["白头鹎"]

        # 新照片：识别时直接参考样本
        site.correct([[rid, 0]], "set", "Alcedo atthis")
        bt.learn_cycle(st, cfg, NAMES, rec, clear(wake))
        Image.new("RGB", (64, 64), (205, 35, 30)).save(photos / "red4.png")
        bt.scan(cfg, st, rec, names=NAMES)
        assert label("red4.png")[0] == "普通翠鸟"

        # 旧照片没有特征（旧版本识别的）：后台补算后也能参考样本
        st.db.execute("DELETE FROM features WHERE path LIKE '%red3.png'")
        st.db.execute("UPDATE photos SET result=? WHERE path LIKE '%red3.png'",
                      (json.dumps([{"sci": "Pycnonotus sinensis", "en": "", "zh": "白头鹎", "score": 0.55,
                                    "box": [0, 0, 64, 64], "det_conf": 0.9, "alternatives": []}]),))
        st.db.commit()
        out = bt.learn_cycle(st, cfg, NAMES, rec, clear(wake), backfill=True)
        assert out["backfilled"] == 1 and label("red3.png")[0] == "普通翠鸟", (out, label("red3.png"))
        st.db.close()


def test_region_prior():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        cfg = make_cfg(root, root)
        clf = FakeFeatureClassifier(cfg)
        img = Image.new("RGB", (32, 32), (1, 2, 3))
        cfg.region = ""
        clf.text_probs = lambda f: __import__("numpy").array([[0.30, 0.05, 0.65]], dtype="float32")
        assert clf.predict([img])[0].sci == "Pycnonotus barbatus"
        cfg.region = "china"
        clf._mask = None
        p = clf.predict([img])[0]
        assert p.sci == "Pycnonotus sinensis" and p.score > 0.7, p


def test_drop_nested_and_fossils():
    # 整只鸟 + 头 + 尾巴：只留整只；旁边另一只鸟保留
    dets = [((100, 100, 140, 130), 0.9), ((50, 50, 300, 300), 0.6), ((250, 260, 300, 300), 0.7),
            ((400, 50, 500, 150), 0.5)]
    assert [b for b, _ in bt.drop_nested(dets)] == [(50, 50, 300, 300), (400, 50, 500, 150)]
    # 名录里没有的化石种（TreeOfLife 里有）不会被选中
    with tempfile.TemporaryDirectory() as d:
        cfg = make_cfg(Path(d), Path(d))
        clf = FakeFeatureClassifier(cfg)
        clf.labels = [["Thambetochen xanion", ""], ["Sibirionetta formosa", "Baikal Teal"]]
        clf.text_probs = lambda f: __import__("numpy").array([[0.6, 0.25]], dtype="float32")
        p = clf.predict([Image.new("RGB", (32, 32), (9, 9, 9))])[0]
        assert p.zh == "花脸鸭" and p.score > 0.9, p


def test_geocoder():
    import web
    calls = []

    def fake_amap(url):
        calls.append(url)
        return {"status": "1", "pois": [{"name": "奥林匹克森林公园", "pname": "北京市", "cityname": "北京市",
                                         "adname": "朝阳区", "address": "科荟路33号",
                                         "location": "116.397228,40.018318"}]}
    g = web.Geocoder("KEY", fetch=fake_amap)
    r = g.search("奥森")
    assert r["source"] == "amap" and r["results"][0]["name"] == "奥林匹克森林公园"
    lat, lon = r["results"][0]["lat"], r["results"][0]["lon"]
    glat, glon = web.wgs2gcj(lat, lon)            # 高德坐标已转回 GPS 坐标
    assert abs(glat - 40.018318) < 1e-5 and abs(glon - 116.397228) < 1e-5 and abs(lon - 116.397228) > 0.003
    g.search("奥森")
    assert len(calls) == 1                         # 有缓存

    def fake_osm(url):
        assert "nominatim" in url
        return [{"name": "Poyang Lake", "display_name": "鄱阳湖, 江西省, 中国", "lat": "29.08", "lon": "116.28"}]
    r = web.Geocoder("", fetch=fake_osm).search("Poyang Lake")
    assert r["source"] == "osm" and r["results"][0]["lat"] == 29.08

    def fake_tdt(url):
        assert "api.tianditu.gov.cn" in url and "tk=TK" in url
        return {"resultType": 1, "status": {"infocode": 1000, "cndesc": "服务正常"},
                "pois": [{"name": "北土城", "address": "北京市朝阳区", "lonlat": "116.394,39.976"},
                         {"name": "坏数据", "lonlat": ""}]}
    r = web.Geocoder("", fetch=fake_tdt, tianditu_key="TK").search("北土城")
    assert r["source"] == "tianditu" and r["results"] == [
        {"name": "北土城", "addr": "北京市朝阳区", "lat": 39.976, "lon": 116.394}], r

    def unreachable(url):
        raise OSError(101, "Network is unreachable")
    try:
        web.Geocoder("", fetch=unreachable).search("北土城")
        raise AssertionError("应该报错")
    except RuntimeError as e:
        assert "AMAP_KEY" in str(e)


if __name__ == "__main__":
    import logging
    import urllib.parse  # noqa: F401
    logging.basicConfig(level=logging.WARNING)
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"✓ {name}")
            except Exception as e:  # noqa: BLE001
                fails += 1
                print(f"✗ {name}: {e!r}")
                import traceback
                traceback.print_exc()
    if not HAS_EXIFTOOL:
        print("（没装 exiftool，跳过了写关键词/GPS 相关的检查）")
    sys.exit(1 if fails else 0)
