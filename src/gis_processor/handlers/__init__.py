"""任务算子包。

具体算子由 ``gis_processor.handlers.build_default_registry`` 统一注册。
"""

from gis_processor.handlers.base import (
    CommandResult,
    GdalCommandError,
    GdalNotFoundError,
    GdalRunner,
    GdalTimeoutError,
    HandlerError,
    HandlerRegistry,
    JobContext,
    JobHandler,
    TaskCanceledError,
    UnknownJobTypeError,
    build_ogr_postgres_conninfo,
)

__all__ = [
    "CommandResult",
    "GdalCommandError",
    "GdalNotFoundError",
    "GdalRunner",
    "GdalTimeoutError",
    "HandlerError",
    "HandlerRegistry",
    "JobContext",
    "JobHandler",
    "TaskCanceledError",
    "UnknownJobTypeError",
    "build_default_registry",
    "build_ogr_postgres_conninfo",
]


def build_default_registry() -> HandlerRegistry:
    """注册并返回全部内置算子（与控制面任务类型白名单一致）。"""

    from gis_processor.handlers.buffer import BufferHandler
    from gis_processor.handlers.build_cog import BuildCogHandler
    from gis_processor.handlers.build_imagery_tiles import BuildImageryTilesHandler
    from gis_processor.handlers.build_terrain import BuildTerrainHandler
    from gis_processor.handlers.clip import ClipHandler
    from gis_processor.handlers.convert_model_3d import ConvertModel3DHandler
    from gis_processor.handlers.extrude_3dtiles import Extrude3DTilesHandler
    from gis_processor.handlers.ingest_vector import IngestVectorHandler
    from gis_processor.handlers.package_3dtiles import Package3DTilesHandler
    from gis_processor.handlers.probe import ProbeHandler

    registry = HandlerRegistry()
    registry.register(ProbeHandler())
    registry.register(IngestVectorHandler())
    registry.register(BuildCogHandler())
    registry.register(BuildImageryTilesHandler())
    registry.register(BuildTerrainHandler())
    registry.register(Package3DTilesHandler())
    registry.register(Extrude3DTilesHandler())
    registry.register(ConvertModel3DHandler())
    registry.register(ClipHandler())
    registry.register(BufferHandler())
    return registry
