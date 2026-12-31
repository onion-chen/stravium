"""``gis-map-server`` 控制台入口：以 Gunicorn + UvicornWorker 多进程方式启动服务。"""

from __future__ import annotations

import sys


def main() -> None:
    """等价于 ``gunicorn -c python:gis_map_server.gunicorn_conf gis_map_server.main:app``。

    该函数不导入 Mapnik，也不连接数据库；真正的渲染与连接均在 Gunicorn Worker
    进程的 lifespan 中初始化。所有参数通过 ``GUNICORN_*``、``PORT`` 等环境变量注入。
    """

    from gunicorn.app.wsgiapp import run

    sys.argv = [
        "gis-map-server",
        "--config",
        "python:gis_map_server.gunicorn_conf",
        "gis_map_server.main:app",
    ]
    run()


if __name__ == "__main__":
    main()
