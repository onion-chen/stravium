# gis-processor 运行镜像：固定 GDAL 3.10.2 基础镜像，非 root 用户运行，内置服务代码、Python 依赖与
# Node 24 工具箱工具链（3D Tiles 后处理 / OSGB 转换）。v1.9 起工具箱 heavy 算子需要 Node 24。
# 构建示例：
#   docker build -t gis-processor:0.1.0 .
#   docker build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple -t gis-processor:0.1.0 .
#
# 注意：Docker Hub 的 node:24 镜像在部分网络不可达，这里直接从 nodejs.org 下载并校验官方 Node 24 运行时。
# tools/toolbox-node/node_modules 会被 .dockerignore 排除，依赖一律在 Linux 构建阶段用 `npm ci` 安装
# （宿主机 Windows 上安装的 sharp/better-sqlite3 等原生模块不能用于 Linux 容器）。

# ---- 阶段 1：Node 24 运行时 + toolbox-node 生产依赖 ----
FROM ghcr.io/osgeo/gdal:ubuntu-small-3.10.2 AS toolbox-node

ARG NODE_VERSION=24.22.0
ARG NODE_SHA256=28ea0a438de9a13bd7891fd758eee6c7819ee8af5442dfd8d45bd65e56d4228c

WORKDIR /opt/toolbox-node

RUN curl -fsSL --retry 3 -o /tmp/node.tar.gz \
        "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.gz" \
    && echo "${NODE_SHA256}  /tmp/node.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/node.tar.gz -C /usr/local --strip-components=1 \
    && rm -f /tmp/node.tar.gz \
    && node --version \
    && npm --version

# 包装脚本（*.mjs）与 package*.json 一并进入 /opt/toolbox-node；依赖只安装生产包。
COPY tools/toolbox-node/ ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund \
    && test -d node_modules/3d-tiles-tools \
    && test -d node_modules/@haot/osgb-converter

# ---- 阶段 2：运行时镜像 ----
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
    TOOLBOX_NODE_MODULES=/opt/toolbox-node/node_modules \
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

# Node 24 运行时（node/npm/npx）与 /opt/toolbox-node（包装脚本 + node_modules）。
# 与 v1.9 契约一致：core 优先读取 TOOLBOX_NODE_MODULES，再回退到 /opt/toolbox-node/node_modules。
COPY --from=toolbox-node /usr/local/bin/node /usr/local/bin/node
COPY --from=toolbox-node /usr/local/bin/npm /usr/local/bin/npm
COPY --from=toolbox-node /usr/local/bin/npx /usr/local/bin/npx
COPY --from=toolbox-node /usr/local/lib/node_modules /usr/local/lib/node_modules
COPY --from=toolbox-node /opt/toolbox-node /opt/toolbox-node

USER 10001:10001

# 仅内部探针端口（/healthz、/readyz、/metrics）；不提供任何业务 HTTP API。
EXPOSE 9090

ENTRYPOINT ["gis-processor"]
