"""应用运行期依赖容器：由 ``create_app`` 构建，路由通过 ``request.app.state.container`` 访问。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from gis_map_server.config import Settings
from gis_map_server.metrics import Metrics

__all__ = ["ServiceContainer"]


@dataclass(slots=True)
class ServiceContainer:
    """一次应用实例共享的配置、目录服务、存储、渲染引擎与指标。

    ``owns_*`` 标记用于 lifespan 只关闭/启动由 ``create_app`` 自己创建的依赖；测试注入的
    Fake 对象不会被打开、注册字体或关闭，避免单测触发真实网络或数据库连接。
    """

    settings: Settings
    catalog: Any
    repo: Any | None
    storage: Any | None
    engine: Any
    metrics: Metrics
    owns_repo: bool = False
    owns_storage: bool = False
    owns_engine: bool = False
    owns_cache: bool = False
