# birdtag 🐦

**给相册里的鸟照片自动认鸟种。** 一个 Docker 容器，放在 NAS 或任何 Linux 机器上跑：自动扫描照片目录，找出拍到鸟的照片，识别出具体鸟种（全球约 1.1 万种，国内鸟种用郑四中文名），按鸟种整理照片，还带一个鸟类图鉴网页，有统计、拍摄地点地图，也能手动改鸟种和改地点。

不依赖任何特定的相册软件：飞牛 fnOS、群晖 Synology、Unraid、威联通、普通 Linux 服务器都能用，只要能跑 Docker。识别完全在本地完成，照片不会上传到任何地方。

[English](#english)

## 功能

- **自动识别鸟种**：先用 YOLO 找出照片里的每只鸟并裁出来，再用 [BioCLIP-2](https://huggingface.co/imageomics/bioclip-2) 识别鸟种。一张照片里有几只鸟都能分别认出来。
- **中文名按郑四**：国内鸟种用郑光美《中国鸟类分类与分布名录》第四版的中文名和目、科；国外鸟种用 AviList 2026 中文名。
- **按鸟种整理照片**：生成 `鸟类图鉴/白头鹎/`、`鸟类图鉴/普通翠鸟/` 这样的文件夹。用硬链接，不额外占空间。没把握的放进 `_待确认`。
- **鸟类图鉴网页**（`http://IP:8090`）：
  - 统计：鸟种数、科数、目数，每年拍到几种、新增几种；
  - 图鉴：每种鸟一张卡片和一面照片墙，可以搜索、排序，按目科分组；
  - 地图：按拍摄地点显示照片，可以只看某一种鸟，支持高德（自动纠偏）和 OpenStreetMap；
  - **改鸟种**：AI 认错了可以直接改，支持整种批量改、“不是鸟”、“认得对”；
  - **会学习**：你改过或点了“认得对”的鸟会被记住，以后遇到很像的鸟优先按你的判断，以前识别过的照片也会自动重新判断；
  - **改地点**：可以用中文或英文搜地名；相机拍的照片没有 GPS，可以按“文件夹 + 日期”整组设置地点，地点会记住，下次直接选；也可以选择把 GPS 写回照片。
- **可选写入照片元数据**：把鸟名写进照片关键词（XMP/IPTC），支持关键词搜索的相册软件就能按鸟名搜。
- **原照片默认不改**：只有开启 `WRITE_METADATA=embed`，或者改地点时勾选“写进照片”，才会写入照片文件。
- 支持 JPG、PNG、HEIC、WEBP、TIFF。增量扫描：只处理新增或修改过的照片；照片删掉后，对应的整理结果也会自动清理。

> 📖 详细的图文步骤和常见问题见 **[使用说明](docs/使用说明.md)**。

## 快速开始

需要 Docker 和 Docker Compose，内存至少 4 GB（建议 8 GB 以上），x86_64 或 ARM64 都可以。

1. 下载本仓库里的 [`docker-compose.yml`](docker-compose.yml)，放进一个新文件夹，例如 `birdtag/`。
2. 改 `docker-compose.yml` 里的三处：
   - `volumes` 里的 `/path/to/your/storage`：改成 NAS 上一个**同时包含**照片目录和输出目录的上级目录。
   - `PHOTO_DIRS`：照片目录（容器内路径，以 `/volume/` 开头）。
   - `OUTPUT_DIR`：按鸟种整理好的文件夹放哪里。
3. 启动：
   ```bash
   docker compose up -d
   ```
4. 浏览器打开 `http://NAS的IP:8090`。

第一次启动会下载模型（约 4.4 GB，国内默认走 hf-mirror.com 镜像），之后每 60 分钟扫描一次新照片。网速慢的话，可以先在电脑上下载好再拷过去，见 [离线下载模型](docs/offline-models.md)。

先用几张照片试试效果：

```bash
# 识别单张照片，只打印结果，不改任何东西
docker exec birdtag python /app/app/birdtag.py --test "/volume/Photos/某张鸟照片.jpg"
```

### 各平台提示

| 平台 | 挂载的上级目录（`volumes` 左边） | 部署方式 |
|---|---|---|
| 飞牛 fnOS | `/vol1/1000`（多块盘时可能是 `/vol2/1000` 等） | Docker → Compose → 新增项目 |
| 群晖 Synology | `/volume1` | Container Manager → 项目 → 新增 |
| Unraid | `/mnt/user` | Compose Manager 插件，或命令行 |
| 威联通 QNAP | `/share` | Container Station → 应用程序 |
| 普通 Linux | 照片所在目录 | `docker compose up -d` |

> 照片目录和输出目录必须在**同一个**挂载里，硬链接才会生效，否则会自动改用符号链接。

## 网页

| 页面 | 能做什么 |
|---|---|
| 图鉴 | 鸟种卡片、搜索、按照片数/时间/名称排序、按目科分组；点开一种鸟看全部照片；“整种改成别的鸟” |
| 地图 | 按拍摄地点显示，图标是鸟的头像，靠近的会自动聚合；可以只看某一种鸟 |
| 地点 | 列出没有地点的照片，按文件夹 + 日期分组，一组一键设置；记住常用地点 |
| 待确认 | 识别把握不大的照片；可以“✓ 认得对”或者改鸟种 |
| 大图 | 每只鸟都可以“改鸟种”；显示 AI 的候选；可以改地点、在地图上定位 |

你改过的鸟种和地点单独保存，重新识别也不会丢。鸟种文件夹、照片关键词、`识别结果.csv` 会跟着自动更新。

**放到外网访问前，务必设置 `WEB_PASSWORD`。** 网页只有一个共享密码，没有多用户和权限管理，适合自己和家人使用。

## 配置

所有配置都通过 `docker-compose.yml` 里的环境变量设置。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `PHOTO_DIRS` | `/photos` | 照片目录，多个用 `;` 隔开 |
| `OUTPUT_DIR` | `/output` | 按鸟种整理的文件夹和 `识别结果.csv` 放这里 |
| `DATA_DIR` | `/data` | 模型、数据库、缩略图 |
| `BIOCLIP_MODEL` | `bioclip-2` | `bioclip` 更快、更省内存，但准确率低一些 |
| `MIN_SCORE` | `0.30` | 低于这个置信度放进 `_待确认` |
| `DET_CONF` | `0.25` | 判断“是不是鸟”的门槛；误检多就调高 |
| `DET_IMGSZ` | `960` | 检测分辨率；远处的小鸟检测不到就调到 `1280` |
| `MAX_BIRDS` | `5` | 每张照片最多识别几只鸟 |
| `LINK_MODE` | `hardlink` | `hardlink` / `symlink` / `copy` / `none` |
| `WRITE_METADATA` | `none` | `embed`：鸟名写进照片关键词；`sidecar`：写到旁边的 `.xmp` 文件 |
| `EXCLUDE` | `@eaDir;#recycle;…` | 跳过的文件夹名 |
| `THREADS` | `2` | 识别用的 CPU 线程数 |
| `LEARN` | `true` | 从你改过/确认过的鸟里学习；`false` 关闭 |
| `LEARN_THRESHOLD` | `0.80` | 和你的样本相似度超过多少才主要参考它；学得太“激进”就调高（如 `0.85`），学不到就调低（如 `0.75`） |
| `REGION` | 空 | `china`：优先在郑四名录里有的鸟种里选（只在国内拍鸟时推荐） |
| `REGION_PENALTY` | `0.1` | `REGION=china` 时国外鸟种的概率乘以这个数；`0` 表示完全不考虑国外鸟种 |
| `SCAN_INTERVAL` | `60` | 扫描间隔（分钟）；`0` 表示跑一次就退出 |
| `WEB_PORT` | `8090` | 网页端口；`0` 表示不开网页 |
| `WEB_PASSWORD` | 空 | 网页密码 |
| `AMAP_KEY` | 空 | 设置地点时搜地名用的高德 Web 服务 Key（免费申请，国内地名最准） |
| `TIANDITU_KEY` | 空 | 天地图 Key（国家地理信息平台，免费申请，坐标无偏移）；两个 Key 都不填就用 OpenStreetMap，NAS 连不上时由浏览器直接查 |
| `HF_ENDPOINT` | — | 模型下载地址，国内用 `https://hf-mirror.com` |

### 命令

```bash
docker exec birdtag python /app/app/birdtag.py --test 照片路径     # 识别单张照片
docker compose run --rm birdtag --limit 20                        # 只处理 20 张新照片
docker compose run --rm birdtag --rescan --once                   # 全部重新识别（手动修正会保留）
```

## 原理

1. **YOLO11n** 检测照片里的鸟（COCO 的 bird 类），给每只鸟裁一张图。没有鸟的照片到这一步就结束，很快。
2. **BioCLIP-2** 对裁出来的图做零样本分类，只在鸟纲（约 1 万种）里选。物种文本向量来自 [TreeOfLife-200M](https://huggingface.co/datasets/imageomics/TreeOfLife-200M)，第一次运行时筛出鸟类并缓存下来。
3. **鸟名**：学名统一到 AviList 2026；中文名、目、科在国内鸟种用郑四。合并脚本在 [`tools/merge_zheng4.py`](tools/merge_zheng4.py)。鸟名表更新后，程序启动时会自动把鸟种文件夹和关键词改成新名字。
4. **学习**：每只鸟的图像特征（BioCLIP 的 768 维向量）存进数据库。你改过或确认过的鸟就是“样本”；识别时先和样本比相似度，很像就按相似度把样本的鸟种和模型自己的判断混合起来。改完鸟种约 20 秒后自动学习，并用存好的特征重新判断其他照片（不用重新跑检测，很快）；手动改过的照片不会被改动。撤销修正，样本也会被忘掉。旧版本识别的照片会在后台补算特征（每只鸟约 1–2 秒），补完后同样参与学习。这不是重新训练模型，所以不需要显卡。
5. 状态保存在 SQLite（`cache/birdtag.db`）里；网页是同一个进程里的轻量 HTTP 服务，只用 Python 标准库。

### 速度参考（Intel N100，2 线程）

- 没有鸟的照片：约 0.3 秒/张
- 有鸟的照片：约 2–3 秒/张（BioCLIP-2）
- 实测：每秒约 0.4 张（照片约八成有鸟）

## 已知限制

- RAW 格式不支持（相机同时存的 JPG 能识别）。
- 识别是 AI 推测，相似种（比如柳莺、鹬）可能认错，可以参考“其他可能”，再手动改。
- 郑四拆分过的种（比如喜鹊 *Pica serica* 和欧亚喜鹊 *Pica pica*），模型可能更偏向训练数据多的那一个，可以用“整种改成别的鸟”批量改正。
- 学习是“找最像的样本”，只对和你改过的照片很像的鸟有效（同一个地点、同一种拍法最明显）；改的样本越多越准。`LEARN_THRESHOLD` 是按经验定的，可能需要按你的照片微调。
- 地图底图要在线加载（高德 / OSM），地图库本身已经打包在项目里。

## 参与贡献

欢迎提 Issue 和 PR。不装 PyTorch 也能跑测试（用假模型）：

```bash
sudo apt install libimage-exiftool-perl   # 或 brew install exiftool
pip install pillow numpy
python tests/test_pipeline.py
```

## 许可

本项目以 [AGPL-3.0](LICENSE) 开源（因为依赖 AGPL 的 ultralytics）。第三方代码、模型和数据的来源与许可见 [NOTICE.md](NOTICE.md)。

---

## English

**birdtag** watches your photo folders, finds birds in each photo, and identifies the species (about 11k birds worldwide), all locally, in one Docker container. It works on any NAS or Linux box (fnOS, Synology, Unraid, QNAP, plain Linux).

- Detection with YOLO11n, then zero-shot species classification with BioCLIP-2, restricted to birds.
- It sorts photos into per-species folders using hard links, so they take no extra space. Bird names can optionally be written into XMP/IPTC keywords.
- The web UI on port 8090 shows species stats, a photo wall for each species, and a map of where photos were taken. You can correct species, add or edit locations in bulk, and optionally write GPS back into the photo files. Corrections are remembered: birds that look like ones you corrected or confirmed are re-scored with a nearest-neighbour memory over BioCLIP image features (`LEARN`, `LEARN_THRESHOLD`), and `REGION=china` prefers species on the Chinese checklist.
- Chinese names follow Zheng Guangmei's *Checklist of Birds of China* (4th ed.) for species found in China, and AviList 2026 for the rest.

Quick start: edit the paths in `docker-compose.yml`, then run `docker compose up -d` and open `http://<host>:8090`. Remove `HF_ENDPOINT` if you are outside mainland China. License: AGPL-3.0.
