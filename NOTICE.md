# 第三方组件与数据

birdtag 自身代码以 AGPL-3.0 发布。它用到下列第三方代码、模型和数据，各自适用其原始许可。

## 打包在仓库里的

| 内容 | 位置 | 来源 | 许可 |
|---|---|---|---|
| Leaflet 1.9.4 | `app/web/vendor/leaflet*` | https://leafletjs.com | BSD-2-Clause（见 `app/web/vendor/LICENSE-leaflet`） |
| Leaflet.markercluster 1.5.3 | `app/web/vendor/leaflet.markercluster.js`、`MarkerCluster*.css` | https://github.com/Leaflet/Leaflet.markercluster | MIT（见 `app/web/vendor/LICENSE-markercluster`） |
| 全球鸟类名表（学名、英文名、AviList 中文名、目科） | `data/bird_names.tsv`、`tools/bird_names_avilist.tsv` | [huashu-bird-sticker](https://github.com/alchaincyf/huashu-bird-sticker) 的 `data/`，整理自 AviList v2026 | MIT（数据部分）；AviList 等上游数据适用其各自的条款 |
| 郑光美《中国鸟类分类与分布名录》第四版中文名、目科（中国观鸟记录中心所用名录） | `tools/zheng4_birdreport.json`，合并进 `data/bird_names.tsv` | [ObeliskGate/eb_checklist_to_birdreport](https://github.com/ObeliskGate/eb_checklist_to_birdreport) | BSD-3-Clause，Copyright 2025 ObeliskGate |

## 运行时下载的（不包含在仓库里）

| 内容 | 来源 | 许可 |
|---|---|---|
| YOLO11n 模型、ultralytics | https://github.com/ultralytics/ultralytics | AGPL-3.0 |
| BioCLIP-2 模型 | https://huggingface.co/imageomics/bioclip-2 | 见模型页 |
| TreeOfLife-200M 物种文本向量 | https://huggingface.co/datasets/imageomics/TreeOfLife-200M | 见数据集页 |
| open_clip | https://github.com/mlfoundations/open_clip | MIT |
| PyTorch | https://pytorch.org | BSD-3-Clause |
| ExifTool | https://exiftool.org | Perl Artistic / GPL |

## 地图底图

网页地图的底图在用户浏览器里在线加载，来自高德地图或 OpenStreetMap（© OpenStreetMap contributors），使用时请遵守各自的服务条款。

## 鸟名的说明

国内鸟种的中文名、目、科以郑光美《中国鸟类分类与分布名录》（第四版）为准，数据取自中国观鸟记录中心所用名录的整理版本。本项目与郑光美、科学出版社和中国观鸟记录中心均无关联。如果你发现名称有误，欢迎提 Issue。
