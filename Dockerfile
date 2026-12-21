# gis-processor 运行镜像：固定 GDAL 3.10.2 基础镜像，非 root 用户运行，仅内置服务代码与 Python 依赖。
# 构建示例：
#   docker build -t gis-processor:0.1.0 .
#   docker build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple -t gis-processor:0.1.0 .

FROM ghcr.io/osgeo/gdal:ubuntu-small-3.10.2

ARG PIP_INDEX_URL=https://pypi.org/simple

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    TZ=UTC \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_INDEX_URL=${PIP_INDEX_URL} \
    WORK_DIR=/app/work \
    PATH=/opt/venv/bin:${PATH}

# 基础镜像自带 Python 3.12 与 GDAL 3.10.2 CLI；仅补装 venv/pip 运行依赖。
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3-pip python3-venv ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv /opt/venv

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir . \
    && groupadd --gid 10001 gisprocessor \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent \
       --shell /usr/sbin/nologin gisprocessor \
    && mkdir -p /app/work \
    && chown -R 10001:10001 /app \
    && chmod 0750 /app/work

USER 10001:10001

# 仅内部探针端口（/healthz、/readyz、/metrics）；不提供任何业务 HTTP API。
EXPOSE 9090

ENTRYPOINT ["gis-processor"]
