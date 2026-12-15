"""鸟类图鉴网页：鸟种统计、拍摄地点地图、照片浏览。

只用 Python 标准库 + Pillow。默认端口 8090。
设置环境变量 WEB_PASSWORD 后需要登录（用户名随意）。
"""
from __future__ import annotations

import base64
import hmac
import io
import json
import logging
import math
import mimetypes
import os
import re
import sqlite3
import subprocess
from birdtag import State, effective_birds, refresh_outputs, write_report
import threading
import time
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlparse
from urllib.request import Request, urlopen

log = logging.getLogger("birdtag.web")
WEB_DIR = Path(__file__).resolve().parent / "web"
BROWSER_OK = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


class Site:
    def __init__(self, cfg, names, wake=None):
        self.cfg = cfg
        self.wake = wake
        self.names = names
        self.db_path = cfg.data_dir / "birdtag.db"
        self.thumb_dir = cfg.data_dir / "thumbs"
        self.thumb_dir.mkdir(parents=True, exist_ok=True)
        self.password = os.environ.get("WEB_PASSWORD", "")
        self.geocoder = Geocoder(os.environ.get("AMAP_KEY", "").strip(),
                                 tianditu_key=os.environ.get("TIANDITU_KEY", "").strip())
        self._cache_key = None
        self._cache = b""
        self._lock = threading.Lock()

    def db(self):
        con = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=30)
        return con

    def db_rw(self):
        return sqlite3.connect(self.db_path, timeout=30)

    # ------------------------------------------------------------ data
    def data_json(self) -> bytes:
        """全部数据一次给前端。按数据库变化缓存。"""
        with self.db() as con:
            key = con.execute("SELECT COUNT(*), MAX(processed_at), SUM(meta) FROM photos").fetchone() \
                + con.execute("SELECT COUNT(*), MAX(updated) FROM locations").fetchone() \
                + con.execute("SELECT COUNT(*), MAX(updated) FROM corrections").fetchone() \
                + tuple(r[0] for r in con.execute("SELECT v FROM kv WHERE k='results_gen'")) \
                + con.execute("SELECT COUNT(DISTINCT path) FROM features").fetchone()
            with self._lock:
                if key == self._cache_key and self._cache:
                    return self._cache
            rows = con.execute("""SELECT p.rowid, p.path, p.result, p.lat, p.lon, p.taken,
                                         l.lat, l.lon, l.place
                                  FROM photos p LEFT JOIN locations l ON l.path = p.path
                                  WHERE p.status='bird' ORDER BY p.taken""").fetchall()
            places = [{"name": n, "lat": round(a, 6), "lon": round(b, 6), "n": c} for n, a, b, c in con.execute(
                """SELECT place, AVG(lat), AVG(lon), COUNT(*) FROM locations
                   WHERE place IS NOT NULL AND place != '' GROUP BY place ORDER BY COUNT(*) DESC""")]
            totals = dict(con.execute("SELECT status, COUNT(*) FROM photos GROUP BY status").fetchall())
            feat_n = con.execute("SELECT COUNT(DISTINCT path) FROM features").fetchone()[0]
            corrections: dict = {}
            for cp, ci, ca, cs in con.execute("SELECT path, idx, action, sci FROM corrections"):
                corrections.setdefault(cp, {})[ci] = (ca, cs)

        min_score = self.cfg.min_score
        photos, species = [], {}
        unsure_n = gps_n = 0
        year_species = defaultdict(set)
        for rid, path, result, lat, lon, taken, mlat, mlon, place in rows:
            src = "e" if lat is not None else ""
            if mlat is not None:  # 手动设置的地点优先
                lat, lon, src = mlat, mlon, "m"
            birds = []
            for b in effective_birds(json.loads(result or "[]"), corrections.get(path, {}), self.names):
                i = b["i"]
                sci = b.get("sci", "")
                zh = b.get("zh", "")
                unsure = b.get("score", 0) < min_score
                birds.append({"i": i, "sci": sci, "zh": zh, "en": b.get("en", ""),
                              "s": round(b.get("score", 0), 3), "u": unsure,
                              "alt": [[n, sc, self.names.lookup(n)] for n, sc in b.get("alternatives", [])],
                              "c": b.get("c", ""), "orig": b.get("orig"),
                              **({"mem": b["mem"]} if b.get("mem") and not b.get("c") else {})})
                if unsure:
                    unsure_n += 1
                    continue
                sp = species.get(sci)
                if sp is None:
                    order, family, family_sci = self.names.taxon(sci)
                    sp = species[sci] = {"sci": sci, "zh": zh, "en": b.get("en", ""),
                                         "order": order, "family": family, "family_sci": family_sci,
                                         "photos": 0, "birds": 0, "first": taken or "", "last": taken or "",
                                         "cover": [rid, i], "best": -1, "gps": 0, "_seen": None,
                                         "places": defaultdict(int)}
                sp["birds"] += 1
                if sp["_seen"] != rid:
                    sp["_seen"] = rid
                    sp["photos"] += 1
                    if lat is not None:
                        sp["gps"] += 1
                    if place:
                        sp["places"][place] += 1
                if taken:
                    sp["first"] = min(sp["first"] or taken, taken)
                    sp["last"] = max(sp["last"], taken)
                    year_species[taken[:4]].add(sci)
                if b.get("score", 0) > sp["best"]:
                    sp["best"] = b.get("score", 0)
                    sp["cover"] = [rid, i]
            if not birds:  # 所有鸟都被标记为“不是鸟”
                continue
            if lat is not None:
                gps_n += 1
            photos.append({"id": rid, "name": Path(path).name, "dir": str(Path(path).parent), "path": path,
                           "t": taken or "", "lat": lat, "lon": lon, "src": src, "place": place or "", "b": birds})
        for sp in species.values():
            sp.pop("_seen", None)
            sp.pop("best", None)
            sp["places"] = sorted(sp["places"].items(), key=lambda kv: -kv[1])

        # 每年“新增”的鸟种（以前没拍到过的）
        seen, years = set(), []
        for y in sorted(year_species):
            new = year_species[y] - seen
            seen |= year_species[y]
            years.append({"year": y, "species": len(year_species[y]), "new": len(new)})

        out = {
            "stats": {
                "species": len(species),
                "families": len({s["family"] or s["family_sci"] or "?" for s in species.values()}),
                "orders": len({s["order"] or "?" for s in species.values()}),
                "bird_photos": len(photos),
                "gps_photos": gps_n,
                "unsure": unsure_n,
                "scanned": sum(totals.values()),
                "no_bird": totals.get("none", 0),
                "errors": totals.get("error", 0),
                "min_score": min_score,
                "learned": sum(1 for c in corrections.values() for a, _ in c.values() if a in ("set", "confirm")),
                "learn_on": bool(getattr(self.cfg, "learn", False)),
                "feat_photos": feat_n,
                "relearned": sum(1 for p in photos for b in p["b"] if b.get("mem")),
            },
            "years": years,
            "places": places,
            "species": sorted(species.values(), key=lambda s: (-s["photos"], s["zh"] or s["en"])),
            "photos": photos,
        }
        body = json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode()
        with self._lock:
            self._cache_key, self._cache = key, body
        return body

    # ------------------------------------------------------------ locations
    def set_location(self, ids: list[int], lat: float, lon: float, place: str, write_exif: bool) -> dict:
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("坐标超出范围")
        place = (place or "").strip()[:60]
        now = time.time()
        written = failed = 0
        with self.db_rw() as con:
            for rid in ids:
                row = con.execute("SELECT path FROM photos WHERE rowid=?", (int(rid),)).fetchone()
                if not row:
                    continue
                path = row[0]
                con.execute("REPLACE INTO locations(path,lat,lon,place,updated) VALUES(?,?,?,?,?)",
                            (path, lat, lon, place, now))
                if write_exif:
                    if write_gps(Path(path), lat, lon):
                        st = Path(path).stat()
                        # 更新大小/时间，免得扫描时以为照片变了而重新识别
                        con.execute("UPDATE photos SET mtime=?, size=?, lat=?, lon=?, meta=1 WHERE path=?",
                                    (st.st_mtime, st.st_size, lat, lon, path))
                        written += 1
                    else:
                        failed += 1
        return {"ok": True, "n": len(ids), "written": written, "failed": failed}

    def clear_location(self, ids: list[int]) -> dict:
        with self.db_rw() as con:
            for rid in ids:
                con.execute("DELETE FROM locations WHERE path=(SELECT path FROM photos WHERE rowid=?)", (int(rid),))
        return {"ok": True}

    # ------------------------------------------------------------ corrections
    def correct(self, items: list, action: str, sci: str) -> dict:
        if action not in ("set", "confirm", "remove", "reset"):
            raise ValueError("未知操作")
        if action == "set":
            sci = self.names.lookup(sci) or ""
            if not sci:
                raise ValueError("名录里找不到这个鸟种")
        st = State(self.db_path)
        n = 0
        try:
            for rid, idx in items:
                row = st.db.execute("SELECT path FROM photos WHERE rowid=?", (int(rid),)).fetchone()
                if not row:
                    continue
                path = row[0]
                old = st.corrections(path)
                st.set_correction(path, int(idx), action, sci)
                try:
                    refresh_outputs(st, self.cfg, self.names, path, old)
                except Exception as e:  # 文件夹/关键词更新失败不影响修正本身
                    log.warning("更新鸟种文件夹/关键词失败 %s：%s", path, e)
                n += 1
            write_report(st, self.cfg, self.names)
        finally:
            st.db.close()
        if self.wake is not None and action in ("set", "confirm", "reset"):
            self.wake.set()  # 叫醒识别程序去学习
        return {"ok": True, "n": n}

    def photo_row(self, rid: int):
        with self.db() as con:
            return con.execute("SELECT path,mtime,result FROM photos WHERE rowid=?", (rid,)).fetchone()

    # ------------------------------------------------------------ images
    def thumb(self, rid: int, idx: int, size: int) -> bytes | None:
        row = self.photo_row(rid)
        if not row:
            return None
        path, mtime, result = row
        f = self.thumb_dir / f"{rid}_{idx}_{size}_{int(mtime or 0)}.jpg"
        if f.exists():
            return f.read_bytes()
        from birdtag import crop_box, open_image
        img = open_image(Path(path))
        birds = json.loads(result or "[]")
        if 0 <= idx < len(birds) and any(birds[idx].get("box", [])):
            img = crop_box(img, birds[idx]["box"], pad=0.35)
            # 裁成正方形，方便做卡片和地图图标
            w, h = img.size
            d = min(w, h)
            img = img.crop(((w - d) // 2, (h - d) // 2, (w - d) // 2 + d, (h - d) // 2 + d))
        img.thumbnail((size, size))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=82)
        data = buf.getvalue()
        f.write_bytes(data)
        return data

    def full(self, rid: int) -> tuple[bytes, str] | None:
        row = self.photo_row(rid)
        if not row:
            return None
        p = Path(row[0])
        if p.suffix.lower() in BROWSER_OK:
            return p.read_bytes(), mimetypes.guess_type(p.name)[0] or "image/jpeg"
        from birdtag import open_image  # HEIC/TIFF 浏览器打不开，转成 JPEG
        img = open_image(p)
        img.thumbnail((2560, 2560))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88)
        return buf.getvalue(), "image/jpeg"


def write_gps(path: Path, lat: float, lon: float) -> bool:
    """把 GPS 写进照片（-P 保留修改时间；in_place 保持硬链接）。"""
    args = ["exiftool", "-q", "-m", "-P", "-overwrite_original_in_place",
            f"-GPSLatitude={abs(lat)}", f"-GPSLatitudeRef={'N' if lat >= 0 else 'S'}",
            f"-GPSLongitude={abs(lon)}", f"-GPSLongitudeRef={'E' if lon >= 0 else 'W'}", str(path)]
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            log.warning("写入 GPS 失败 %s：%s", path, (r.stderr or r.stdout).strip())
        return r.returncode == 0
    except Exception as e:
        log.warning("写入 GPS 失败 %s：%s", path, e)
        return False


# ---------------------------------------------------------------- 地名搜索

def _out_of_china(lat, lon):
    return lon < 72.004 or lon > 137.8347 or lat < 0.8293 or lat > 55.8271


def wgs2gcj(lat: float, lon: float) -> tuple[float, float]:
    if _out_of_china(lat, lon):
        return lat, lon
    a, ee = 6378245.0, 0.00669342162296594323
    x, y = lon - 105.0, lat - 35.0
    dlat = -100 + 2 * x + 3 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    dlat += (20 * math.sin(6 * x * math.pi) + 20 * math.sin(2 * x * math.pi)) * 2 / 3
    dlat += (20 * math.sin(y * math.pi) + 40 * math.sin(y / 3 * math.pi)) * 2 / 3
    dlat += (160 * math.sin(y / 12 * math.pi) + 320 * math.sin(y * math.pi / 30)) * 2 / 3
    dlon = 300 + x + 2 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    dlon += (20 * math.sin(6 * x * math.pi) + 20 * math.sin(2 * x * math.pi)) * 2 / 3
    dlon += (20 * math.sin(x * math.pi) + 40 * math.sin(x / 3 * math.pi)) * 2 / 3
    dlon += (150 * math.sin(x / 12 * math.pi) + 300 * math.sin(x / 30 * math.pi)) * 2 / 3
    rad = lat / 180 * math.pi
    m = 1 - ee * math.sin(rad) ** 2
    sm = math.sqrt(m)
    dlat = dlat * 180 / ((a * (1 - ee)) / (m * sm) * math.pi)
    dlon = dlon * 180 / (a / sm * math.cos(rad) * math.pi)
    return lat + dlat, lon + dlon


def gcj2wgs(lat: float, lon: float) -> tuple[float, float]:
    """高德坐标 -> GPS 坐标（迭代，误差 < 1 米）"""
    if _out_of_china(lat, lon):
        return lat, lon
    wl, wo = lat, lon
    for _ in range(4):
        gl, go = wgs2gcj(wl, wo)
        wl, wo = wl - (gl - lat), wo - (go - lon)
    return wl, wo


def _http_json(url: str, timeout: float = 8):
    req = Request(url, headers={"User-Agent": "birdtag/1.0 (self-hosted bird photo tagger)",
                                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"})
    with urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class Geocoder:
    """地名 -> 坐标（WGS84）。
    优先级：高德（AMAP_KEY，国内最准）> 天地图（TIANDITU_KEY，国家地理信息平台，坐标无偏移）
    > OpenStreetMap（不用 Key，但国内经常连不上）。"""

    def __init__(self, amap_key: str = "", fetch=_http_json, tianditu_key: str = ""):
        self.amap_key = amap_key
        self.tianditu_key = tianditu_key
        self.fetch = fetch
        self._cache: dict[str, list] = {}
        self._last = 0.0
        self._lock = threading.Lock()

    def search(self, q: str) -> dict:
        q = (q or "").strip()[:80]
        if not q:
            return {"source": "", "results": []}
        source = "amap" if self.amap_key else "tianditu" if self.tianditu_key else "osm"
        key = f"{source}|{q}"
        if key in self._cache:
            return {"source": source, "results": self._cache[key]}
        if source == "amap":
            res = self._amap(q)
        elif source == "tianditu":
            res = self._tianditu(q)
        else:
            try:
                res = self._osm(q)
            except OSError as e:
                raise RuntimeError("NAS 连不上 OpenStreetMap（国内经常连不上）。建议在设置里填一个免费的高德 Key（AMAP_KEY）"
                                   "或天地图 Key（TIANDITU_KEY）。原始错误：" + str(e)) from e
        if len(self._cache) > 500:
            self._cache.clear()
        self._cache[key] = res
        return {"source": source, "results": res}

    def _amap(self, q: str) -> list:
        d = self.fetch("https://restapi.amap.com/v3/place/text?" + urlencode(
            {"keywords": q, "key": self.amap_key, "offset": 10, "page": 1, "extensions": "base"}))
        if str(d.get("status")) != "1":
            raise RuntimeError("高德地名搜索失败：" + str(d.get("info") or d))
        out = []
        for p in d.get("pois") or []:
            loc = p.get("location") or ""
            if "," not in loc:
                continue
            lon, lat = (float(v) for v in loc.split(",")[:2])
            lat, lon = gcj2wgs(lat, lon)
            addr = "".join(x for x in (p.get("pname"), p.get("cityname"), p.get("adname")) if isinstance(x, str))
            if isinstance(p.get("address"), str):
                addr += " " + p["address"]
            out.append({"name": p.get("name", ""), "addr": addr.strip(), "lat": round(lat, 6), "lon": round(lon, 6)})
        return out

    def _tianditu(self, q: str) -> list:
        post = json.dumps({"keyWord": q, "level": 12, "mapBound": "-180,-90,180,90", "queryType": 1,
                           "start": 0, "count": 10}, ensure_ascii=False)
        d = self.fetch("https://api.tianditu.gov.cn/v2/search?" + urlencode(
            {"postStr": post, "type": "query", "tk": self.tianditu_key}))
        st = d.get("status") or {}
        if isinstance(st, dict) and str(st.get("infocode", "1000")) != "1000":
            raise RuntimeError("天地图地名搜索失败：" + str(st.get("cndesc") or st))

        def pt(x):
            parts = [v for v in re.split(r"[ ,]+", str(x.get("lonlat") or "").strip()) if v]
            if len(parts) < 2:
                return None
            # 天地图坐标是 CGCS2000，和 GPS（WGS84）差别在厘米级，直接用
            return {"name": x.get("name", ""), "addr": x.get("address") or x.get("adminName") or "",
                    "lat": round(float(parts[1]), 6), "lon": round(float(parts[0]), 6)}
        cands = list(d.get("pois") or [])
        if isinstance(d.get("area"), dict):
            cands.append(d["area"])
        stats = d.get("statistics") or {}
        if isinstance(stats, dict):
            cands += stats.get("priorityCitys") or []
        return [r for r in (pt(x) for x in cands if isinstance(x, dict)) if r]

    def _osm(self, q: str) -> list:
        with self._lock:  # Nominatim 要求每秒最多 1 次请求
            wait = 1.0 - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
        d = self.fetch("https://nominatim.openstreetmap.org/search?" + urlencode(
            {"q": q, "format": "jsonv2", "limit": 8, "accept-language": "zh-CN,zh,en"}))
        out = []
        for p in d or []:
            full = p.get("display_name", "")
            name = p.get("name") or full.split(",")[0]
            out.append({"name": name, "addr": full, "lat": round(float(p["lat"]), 6), "lon": round(float(p["lon"]), 6)})
        return out


def make_handler(site: Site):
    class H(BaseHTTPRequestHandler):
        server_version = "birdtag"

        def log_message(self, fmt, *args):
            log.debug(fmt, *args)

        def send(self, code, body: bytes, ctype="text/plain; charset=utf-8", cache="no-cache"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def authed(self) -> bool:
            if not site.password:
                return True
            h = self.headers.get("Authorization", "")
            if h.startswith("Basic "):
                try:
                    pw = base64.b64decode(h[6:]).decode().split(":", 1)[1]
                    if hmac.compare_digest(pw, site.password):
                        return True
                except Exception:
                    pass
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="birdtag", charset="UTF-8"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False

        def do_POST(self):
            if not self.authed():
                return
            # 防跨站提交：只接受本页面 JS 发出的请求
            if self.headers.get("X-Birdtag") != "1":
                return self.send(403, b"forbidden")
            try:
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(min(n, 2_000_000)) or b"{}")
                ids = [int(i) for i in body.get("ids", [])][:20000]
                path = urlparse(self.path).path
                if path == "/api/correct":
                    items = [(int(a), int(b)) for a, b in body.get("items", [])][:20000]
                    r = site.correct(items, str(body.get("action", "")), str(body.get("sci", "")))
                elif path == "/api/location":
                    r = site.set_location(ids, float(body["lat"]), float(body["lon"]),
                                          str(body.get("place", "")), bool(body.get("write_exif")))
                elif path == "/api/location/clear":
                    r = site.clear_location(ids)
                else:
                    return self.send(404, b"not found")
                return self.send(200, json.dumps(r, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            except (ValueError, KeyError, TypeError) as e:
                return self.send(400, json.dumps({"error": str(e)}, ensure_ascii=False).encode(),
                                 "application/json; charset=utf-8")
            except Exception as e:
                log.warning("保存地点出错：%s", e)
                return self.send(500, b"error")

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            if not self.authed():
                return
            u = urlparse(self.path)
            parts = [unquote(p) for p in u.path.split("/") if p]
            q = parse_qs(u.query)
            try:
                if not parts:
                    return self.static("index.html")
                if parts[0] == "static":
                    return self.static("/".join(parts[1:]))
                if parts == ["api", "names"]:
                    res = site.names.search(q.get("q", [""])[0])
                    return self.send(200, json.dumps(res, ensure_ascii=False).encode(), "application/json; charset=utf-8")
                if parts == ["api", "geocode"]:
                    try:
                        res = site.geocoder.search(q.get("q", [""])[0])
                    except Exception as e:  # 网络不通、key 不对等
                        log.warning("地名搜索失败：%s", e)
                        return self.send(502, json.dumps({"error": str(e)[:200]}, ensure_ascii=False).encode(),
                                         "application/json; charset=utf-8")
                    return self.send(200, json.dumps(res, ensure_ascii=False).encode(), "application/json; charset=utf-8")
                if parts == ["api", "data"]:
                    if not site.db_path.exists():
                        return self.send(200, b'{"empty":true}', "application/json")
                    return self.send(200, site.data_json(), "application/json; charset=utf-8")
                if parts[0] == "thumb" and len(parts) == 3:
                    size = min(800, max(64, int(q.get("s", ["360"])[0])))
                    data = site.thumb(int(parts[1]), int(parts[2]), size)
                    if data is None:
                        return self.send(404, b"not found")
                    return self.send(200, data, "image/jpeg", "max-age=86400")
                if parts[0] == "photo" and len(parts) == 2:
                    r = site.full(int(parts[1]))
                    if r is None:
                        return self.send(404, b"not found")
                    return self.send(200, r[0], r[1], "max-age=86400")
                return self.send(404, b"not found")
            except (ValueError, FileNotFoundError):
                return self.send(404, b"not found")
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as e:
                log.warning("网页请求出错 %s：%s", self.path, e)
                return self.send(500, b"error")

        def static(self, rel: str):
            f = (WEB_DIR / rel).resolve()
            if WEB_DIR not in f.parents or not f.is_file():
                return self.send(404, b"not found")
            ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            return self.send(200, f.read_bytes(), ctype, "max-age=3600" if "vendor" in rel else "no-cache")

    return H


def start(cfg, names, port: int, block: bool = False, wake=None):
    from birdtag import State
    State(cfg.data_dir / "birdtag.db").db.close()  # 确保数据库和表已建好
    site = Site(cfg, names, wake)
    httpd = ThreadingHTTPServer(("0.0.0.0", port), make_handler(site))
    httpd.daemon_threads = True
    log.info("鸟类图鉴网页已启动：http://<NAS 的 IP>:%d", port)
    if block:
        httpd.serve_forever()
    else:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd
