#!/usr/bin/env python3
"""把郑光美《中国鸟类分类与分布名录》第四版（郑四）的中文名/目/科合并进鸟名表。

国内有分布的鸟种用郑四的中文名和目科；国外的鸟种保留 AviList 中文名。
输入：
  bird_names_avilist.tsv   AviList 2026 鸟名表（来自 huashu-bird-sticker，MIT）
  zheng4_birdreport.json   中国观鸟记录中心使用的郑四名录（来自 ObeliskGate/eb_checklist_to_birdreport，BSD-3）
输出：
  ../data/bird_names.tsv
"""
import json
import re
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
src_tsv = here / "bird_names_avilist.tsv"
src_z4 = here / "zheng4_birdreport.json"
out = here.parent / "data" / "bird_names.tsv"

norm = lambda s: re.sub(r"[^a-z]", "", s.lower().replace("grey", "gray"))

rows: dict[str, list[str]] = {}
for line in open(src_tsv, encoding="utf-8"):
    if line.startswith("#") or not line.strip():
        continue
    p = line.rstrip("\n").split("\t")
    p += [""] * (7 - len(p))
    rows[p[0]] = p[:7] + ["0"]          # 第 8 列：中国有分布

by_en = {norm(p[2]): p[6] for p in rows.values() if p[2] and p[0] == p[6]}
genus_family = {}
for p in rows.values():
    if p[0] == p[6] and p[5]:
        genus_family.setdefault(p[0].split()[0], p[5])

family_latin = {}
for p in rows.values():
    if p[4] and p[5]:
        family_latin.setdefault(p[4], p[5])

z4 = list(json.load(open(src_z4, encoding="utf-8")).values())
claimed: dict[str, str] = {}   # AviList 种 -> 已经认领它的郑四学名
stats = {"direct": 0, "synonym": 0, "by_en": 0, "by_zh": 0, "split": 0, "new": 0, "renamed": 0}

by_zh_ep = {}
for p in rows.values():
    if p[0] == p[6] and p[1]:
        by_zh_ep[(p[1], p[0].split()[-1][:5])] = p[0]

def accepted_of(sci, en, zh):
    if sci in rows:
        return rows[sci][6] or sci, ("direct" if rows[sci][6] in ("", sci) else "synonym")
    a = by_en.get(norm(en))
    if a:
        return a, "by_en"
    # 换了属名：中文名相同 + 种加词词干相同（属变了词尾阴阳性也会变）
    a = by_zh_ep.get((zh, sci.split()[-1][:5]))
    return (a, "by_zh") if a else (None, "new")

# 先处理学名直接对上的，保证“本名”优先认领
z4.sort(key=lambda x: 0 if x["拉丁名"].strip() in rows and rows[x["拉丁名"].strip()][6] == x["拉丁名"].strip() else 1)
for x in z4:
    sci, zh, en = x["拉丁名"].strip(), x["中文名"].strip(), x["英文名"].strip()
    order, family = x["目"].strip(), x["科"].strip()
    acc, how = accepted_of(sci, en, zh)
    if acc and acc in rows and acc not in claimed:
        claimed[acc] = sci
        r = rows[acc]
        if r[1] != zh:
            stats["renamed"] += 1
        r[1], r[3], r[4], r[7] = zh, order, family, "1"
        if sci != acc:   # 郑四用的学名也能查到这个种
            rows[sci] = [sci, zh, r[2], order, family, r[5], acc, "1"]
        stats[how] += 1
    else:
        # 郑四单独成种（新名录合并了），或新名录里没有：单独一行
        fam = (rows[acc][5] if acc and acc in rows else "") or genus_family.get(sci.split()[0], "") \
            or family_latin.get(family, "")
        rows[sci] = [sci, zh, en, order, family, fam, sci, "1"]
        stats["split" if acc else "new"] += 1

# 中文名重复检查：国外种和郑四名撞名时，国外种的名字加注英文名
seen = {}
for p in sorted(rows.values(), key=lambda p: p[7] != "1"):
    if p[0] != p[6] or not p[1]:
        continue
    if p[1] in seen and seen[p[1]] != p[0]:
        p[1] = f"{p[1]}（{p[2]}）"
    seen.setdefault(p[1], p[0])
# 同义名行跟随现行名
for p in rows.values():
    if p[0] != p[6] and p[6] in rows:
        a = rows[p[6]]
        p[1], p[3], p[4], p[7] = a[1], a[3], a[4], a[7]

with open(out, "w", encoding="utf-8") as f:
    f.write("# scientific_name\tzh\ten\torder_zh\tfamily_zh\tfamily\taccepted_name\tin_china\n")
    f.write("# 国外鸟种：AviList 2026 中文名，来自 huashu-bird-sticker（MIT）\n")
    f.write("# 国内鸟种：郑光美《中国鸟类分类与分布名录》第四版，数据来自 ObeliskGate/eb_checklist_to_birdreport（BSD-3）\n")
    for k in sorted(rows):
        f.write("\t".join(rows[k]) + "\n")
print(stats, "共", len(rows), "行，中国鸟种", sum(1 for p in rows.values() if p[7] == "1" and p[0] == p[6]))
