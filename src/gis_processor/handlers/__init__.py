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
    from gis_processor.handlers.build_geology_model import BuildGeologyModelHandler
    from gis_processor.handlers.build_imagery_tiles import BuildImageryTilesHandler
    from gis_processor.handlers.build_terrain import BuildTerrainHandler
    from gis_processor.handlers.clip import ClipHandler
    from gis_processor.handlers.contour import ContourHandler
    from gis_processor.handlers.convert_model_3d import ConvertModel3DHandler
    from gis_processor.handlers.extrude_3dtiles import Extrude3DTilesHandler
    from gis_processor.handlers.ingest_gravity_field import IngestGravityFieldHandler
    from gis_processor.handlers.ingest_imagery_tiles import IngestImageryTilesHandler
    from gis_processor.handlers.ingest_terrain_tiles import IngestTerrainTilesHandler
    from gis_processor.handlers.ingest_three_model import IngestThreeModelHandler
    from gis_processor.handlers.ingest_vector import IngestVectorHandler
    from gis_processor.handlers.package_3dtiles import Package3DTilesHandler
    from gis_processor.handlers.probe import ProbeHandler
    from gis_processor.handlers.reproject import ReprojectHandler
    from gis_processor.handlers.simplify import SimplifyHandler
    from gis_processor.handlers.toolbox_3dtiles_compress import Toolbox3DTilesCompressHandler
    from gis_processor.handlers.toolbox_3dtiles_merge import Toolbox3DTilesMergeHandler
    from gis_processor.handlers.toolbox_3dtiles_process import Toolbox3DTilesProcessHandler
    from gis_processor.handlers.toolbox_3dtiles_transform import Toolbox3DTilesTransformHandler
    from gis_processor.handlers.toolbox_dem_contour import ToolboxDemContourHandler
    from gis_processor.handlers.toolbox_format_reproject import (
        ToolboxFormatConvertHandler,
        ToolboxFormatReprojectHandler,
        ToolboxReprojectHandler,
    )
    from gis_processor.handlers.toolbox_imagery import (
        ToolboxImageryClipHandler,
        ToolboxImageryMosaicHandler,
        ToolboxImageryNodataHandler,
        ToolboxImageryTilesHandler,
    )
    from gis_processor.handlers.toolbox_imagery_process import ToolboxImageryProcessHandler
    from gis_processor.handlers.toolbox_model_convert import ToolboxModelConvertHandler
    from gis_processor.handlers.toolbox_model_to_3dtiles import ToolboxModelTo3DTilesHandler
    from gis_processor.handlers.toolbox_osgb import ToolboxOsgb3DTilesHandler
    from gis_processor.handlers.toolbox_pointcloud import ToolboxPointCloud3DTilesHandler
    from gis_processor.handlers.toolbox_terrain_mosaic import ToolboxTerrainMosaicHandler
    from gis_processor.handlers.toolbox_terrain_tiles import ToolboxTerrainTilesHandler
    from gis_processor.handlers.toolbox_tiles_package import ToolboxTilesPackageHandler
    from gis_processor.handlers.toolbox_vector_simplify import ToolboxVectorSimplifyHandler
    from gis_processor.handlers.toolbox_vector_tiles import ToolboxVectorTilesHandler
    from gis_processor.handlers.toolbox_white_model import ToolboxWhiteModel3DTilesHandler

    registry = HandlerRegistry()
    registry.register(ProbeHandler())
    registry.register(IngestVectorHandler())
    registry.register(BuildCogHandler())
    registry.register(BuildImageryTilesHandler())
    registry.register(IngestImageryTilesHandler())
    registry.register(BuildTerrainHandler())
    registry.register(IngestTerrainTilesHandler())
    registry.register(Package3DTilesHandler())
    registry.register(Extrude3DTilesHandler())
    registry.register(ConvertModel3DHandler())
    registry.register(IngestThreeModelHandler())
    registry.register(IngestGravityFieldHandler())
    registry.register(BuildGeologyModelHandler())
    registry.register(ReprojectHandler())
    registry.register(SimplifyHandler())
    registry.register(ContourHandler())
    registry.register(ClipHandler())
    registry.register(BufferHandler())
    registry.register(ToolboxImageryTilesHandler())
    registry.register(ToolboxTerrainTilesHandler())
    registry.register(ToolboxTerrainMosaicHandler())
    registry.register(ToolboxDemContourHandler())
    registry.register(ToolboxVectorTilesHandler())
    registry.register(ToolboxVectorSimplifyHandler())
    registry.register(ToolboxReprojectHandler())
    registry.register(ToolboxFormatConvertHandler())
    registry.register(ToolboxWhiteModel3DTilesHandler())
    registry.register(ToolboxModelTo3DTilesHandler())
    registry.register(ToolboxModelConvertHandler())
    registry.register(ToolboxPointCloud3DTilesHandler())
    registry.register(ToolboxOsgb3DTilesHandler())
    registry.register(Toolbox3DTilesTransformHandler())
    registry.register(Toolbox3DTilesMergeHandler())
    registry.register(Toolbox3DTilesCompressHandler())
    registry.register(ToolboxTilesPackageHandler())
    # 已废弃兼容算子（6 个）：仅保留历史任务重试兼容，控制面不再允许新提交。
    # 影像 mosaic / clip / nodata 在 v1.13 下线，与旧复合算子一同归入 legacy 区。
    registry.register(ToolboxImageryProcessHandler())
    registry.register(ToolboxImageryMosaicHandler())
    registry.register(ToolboxImageryClipHandler())
    registry.register(ToolboxImageryNodataHandler())
    registry.register(Toolbox3DTilesProcessHandler())
    registry.register(ToolboxFormatReprojectHandler())
    return registry
