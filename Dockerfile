FROM python:3.11-slim

LABEL org.opencontainers.image.title="birdtag" \
      org.opencontainers.image.description="自动识别相册里的鸟种：按鸟种整理照片、鸟类图鉴网页、拍摄地点地图" \
      org.opencontainers.image.licenses="AGPL-3.0-only"

# 网络慢可以换镜像源，例如：
#   docker compose build --build-arg PIP_MIRROR=https://mirrors.aliyun.com/pypi/simple/
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
ARG PIP_MIRROR=https://pypi.org/simple
ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends libimage-exiftool-perl libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

# 只装 CPU 版 PyTorch（普通 NAS 没有 CUDA，CPU 版小得多）
RUN pip install torch torchvision --index-url ${TORCH_INDEX_URL} --extra-index-url ${PIP_MIRROR}

COPY requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt -i ${PIP_MIRROR} --timeout 60 --retries 5

COPY app /app/app
COPY data /app/data
WORKDIR /app
EXPOSE 8090
ENTRYPOINT ["python", "/app/app/birdtag.py"]
