# Ubuntu 24.04 提供 Python 3.12 与 Mapnik 3.1.0 的系统包；版本全部显式固定。
# 默认锁定官方 Ubuntu 24.04 标签；内网/离线环境可通过 --build-arg 指向已验证的等价镜像。
# APT_MIRROR 仅替换 Ubuntu 软件源主机（默认 archive.ubuntu.com）；本机联调可指向可用内网/国内镜像，
# 不改变任何包版本 pin。
ARG BASE_IMAGE=ubuntu:24.04
ARG APT_MIRROR=archive.ubuntu.com
FROM ${BASE_IMAGE}
ARG APT_MIRROR

LABEL org.opencontainers.image.title="gis-map-server" \
      org.opencontainers.image.description="Stateless read-only Mapnik OGC and tile rendering service" \
      org.opencontainers.image.version="1.0.0"

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PORT=8000 \
    FONT_DIRECTORY=/usr/share/fonts \
    STYLE_CACHE_DIR=/var/cache/gis-map-server/styles \
    PROMETHEUS_MULTIPROC_DIR=/tmp/gis-map-server-prometheus

# Mapnik 版本锁定：
#   libmapnik3.1t64 = 3.1.0+ds-7ubuntu2（C++ 核心，含 postgis.input / gdal.input 插件）
#   python3-mapnik  = 1:0.0~20200224-7da019cf9-5build3（CPython 3.12 绑定）
# 不要安装 pip 的 mapnik（无此发行包），也不要替换为 :latest。
RUN if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then \
        sed -i "s|http://archive.ubuntu.com/ubuntu|http://${APT_MIRROR}/ubuntu|g; s|http://security.ubuntu.com/ubuntu|http://${APT_MIRROR}/ubuntu|g" /etc/apt/sources.list.d/ubuntu.sources; \
    fi \
    && if [ -f /etc/apt/sources.list ]; then \
        sed -i "s|http://archive.ubuntu.com/ubuntu|http://${APT_MIRROR}/ubuntu|g; s|http://security.ubuntu.com/ubuntu|http://${APT_MIRROR}/ubuntu|g" /etc/apt/sources.list; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        tzdata \
        python3 \
        python3-venv \
        libmapnik3.1t64=3.1.0+ds-7ubuntu2 \
        python3-mapnik=1:0.0~20200224-7da019cf9-5build3 \
        fonts-noto-cjk=1:20230817+repack1-3 \
    && rm -rf /var/lib/apt/lists/*

# 固定 UID/GID 便于 K8s runAsNonRoot 与 emptyDir fsGroup 使用；非 root 运行。
RUN groupadd --system --gid 10001 gis \
    && useradd --system --uid 10001 --gid gis --home-dir /app --no-create-home \
        --shell /usr/sbin/nologin gis \
    && python3 -m venv --system-site-packages /opt/venv \
    && mkdir -p /app /var/cache/gis-map-server/styles /tmp/gis-map-server-prometheus \
    && chown -R gis:gis /var/cache/gis-map-server /tmp/gis-map-server-prometheus

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src

# 运行时依赖全部来自 pyproject 的精确版本锁定；apt 的 python3-mapnik 通过
# --system-site-packages 暴露给 /opt/venv 中的 Python 3.12。
RUN /opt/venv/bin/pip install --no-cache-dir .

USER gis:gis
EXPOSE 8000
STOPSIGNAL SIGTERM

# Gunicorn 多进程 + Uvicorn Worker；Worker 数由 gunicorn_conf.py 按 CPU 亲和性/CFS 配额计算。
CMD ["gunicorn", "--config", "python:gis_map_server.gunicorn_conf", "gis_map_server.main:app"]
