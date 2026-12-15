# 离线下载模型

NAS 网速慢时用这个方法。一共 5 个文件，大约 4.4 GB。用电脑下载好，按下面的文件夹结构放到 NAS 上，程序启动时会直接用本地文件，不再联网下载。

## 一、下载这 5 个文件

链接都是国内镜像 hf-mirror.com，浏览器点开就会开始下载。大文件建议用迅雷、IDM 等下载工具，支持断点续传。

### 1. 找鸟模型（约 5.4 MB）
- `yolo11n.pt`
  https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n.pt

### 2. 识别鸟种模型 BioCLIP-2（2 个文件）
- `open_clip_config.json`（几 KB）
  https://hf-mirror.com/imageomics/bioclip-2/resolve/main/open_clip_config.json
- 权重文件（约 1.6 GB）。**下面两个链接里能下载的那一个就行，不用两个都下：**
  - https://hf-mirror.com/imageomics/bioclip-2/resolve/main/open_clip_model.safetensors
  - https://hf-mirror.com/imageomics/bioclip-2/resolve/main/open_clip_pytorch_model.bin

  两个都打不开的话，进 https://hf-mirror.com/imageomics/bioclip-2/tree/main ，下载列表里最大的那个 `open_clip_…` 文件。

### 3. 物种数据（2 个文件）
- `txt_emb_species.npy`（约 2.6 GB）
  https://hf-mirror.com/datasets/imageomics/TreeOfLife-200M/resolve/main/embeddings/txt_emb_species.npy
- `txt_emb_species.json`（约 90 MB）
  https://hf-mirror.com/datasets/imageomics/TreeOfLife-200M/resolve/main/embeddings/txt_emb_species.json

## 二、放到 NAS 上

在放 `docker-compose.yml` 的文件夹里，按下面的结构建文件夹并放好文件（`cache` 文件夹可能已经有了）：

```
birdtag/
└── cache/
    └── models/
        ├── yolo11n.pt
        ├── bioclip-2/
        │   ├── open_clip_config.json
        │   └── open_clip_model.safetensors   ← 或 open_clip_pytorch_model.bin
        └── bioclip-2-species/
            ├── txt_emb_species.npy
            └── txt_emb_species.json
```

文件夹名和文件名要**一字不差**。浏览器下载有时会给文件名加上 `(1)`，或者改掉扩展名，放之前检查一下。

拷贝方法：在电脑上用 SMB 打开 NAS 的共享文件夹直接拖进去，或者用 NAS 的文件管理网页上传。

## 三、启动

重启容器（`docker compose restart`，或者在 NAS 的 Docker 界面里重启），然后看日志：

- 看到 `从本地加载 bioclip-2 模型` 和 `从本地读取物种向量`，说明文件放对了。
- 第一次启动会从 2.6 GB 的物种数据里筛出约 1 万种鸟，存成一个小文件 `cache/aves_bioclip-2.npz`，需要几分钟。
- 看到 `鸟类物种库：xxxx 种` 后就开始识别照片了。

筛选完成后，`bioclip-2-species` 这个文件夹（2.7 GB）就可以删掉，省空间。

## 常见问题

- **日志里还是出现“联网下载”**：说明文件夹或文件名不对，对照上面的结构检查。
- **出现“物种文件里没有找到鸟类”**：`.json` 文件没下完整，重新下载。
- **报错里有 `safetensors` 或 `pickle`**：权重文件没下完整，重新下载。
