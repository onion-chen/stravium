"""``toolbox_terrain_tiles`` 算子：DEM 镶嵌与 Quantized-Mesh / Terrain-RGB 地形切片。

参数（camelCase 为主，兼容 snake_case 别名）：

* ``format``：``quantized_mesh``（默认）| ``terrain_rgb``；
* ``minZoom`` / ``maxZoom``：默认 0 / 14，允许 0..18；实际受 ``MAX_TERRAIN_ZOOM``
  钳制与 ``MAX_TERRAIN_TILES`` 总量约束（钳制/降级写入 warnings）；
* ``vertexNormals``（默认 true）：Quantized-Mesh 写入 ``octvertexnormals`` 扩展；
* ``waterMask``（默认 false）：Quantized-Mesh 写入 ``watermask`` 扩展；
* ``outputPackage``：``directory``（默认）| ``zip`` | ``mbtiles``。

输入：DEM（``.tif/.tiff/.img/.dem/.hgt/.vrt``）文件/目录/ZIP 或 dataset；多输入先经
``build_mosaic`` 统一 CRS/NoData/分辨率镶嵌。缺少 CRS、WGS84 范围或 ``geoTransform``
时明确报错。

两种输出：

* **Terrain-RGB**：复用 ``terrain_tiles`` 的 Web Mercator XYZ 切片与 PNG 编码，
  输出 ``layer.json``（scheme=xyz，format=terrain-rgb，Mapbox 编码说明）与
  ``{z}/{x}/{y}.png``；
* **Quantized-Mesh 1.0**：EPSG:4326 全球地理瓦片金字塔（0 级 2×1，TMS y 自南向北，
  与 Cesium ``GeographicTilingScheme`` 一致），把 DEM 重采样到与最高层级瓦片顶点对齐
  的全球采样网格，逐瓦片生成 65×65 规则网格并编码（gzip）。相邻瓦片共享同一全局
  采样网格，边缘顶点高度严格一致。``layer.json`` 含 ``format=quantized-mesh-1.0``、
  ``scheme=tms``、``projection=EPSG:4326``、``available``（TMS 行号）与 ``extensions``。
  Cesium 通常要求 0 级起完整金字塔，因此 ``minZoom>0`` 会被忽略并记录 warning。

产物布局（``primary_file``）：

* ``directory``：``layer.json`` + 瓦片位于 ``tb.output_dir`` 根（``primary_file=layer.json``）；
* ``zip``：``terrain.zip``，包内根为 ``layer.json`` + 瓦片（``primary_file=terrain.zip``）；
* ``mbtiles``：``terrain.mbtiles``（标准 ``metadata`` + ``tiles`` 表，TMS 行号；Quantized-Mesh
  的 ``layer.json`` 写入 metadata 的 ``layerJson`` 键；``primary_file=terrain.mbtiles``）。

地形数据集沿用平台约定：``srid=4326``、``bbox`` 为 WGS84；瓦片栅格 CRS 另见
summary 的 ``tileSrid``（Terrain-RGB 为 3857，Quantized-Mesh 为 4326）。
"""

from __future__ import annotations

import json
import math
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.terrain_tiles import (
    DEFAULT_TILE_NODATA,
    TILE_SIZE,
    build_layer_json,
    compute_elevation_stats,
    compute_valid_bounds,
    encode_terrain_tile_png,
    fitting_zoom_for_bbox,
    maxzoom_ground_resolution,
    plan_zoom_levels,
    read_envi_float32,
    terrain_encoding_metadata,
    tile_grid_extent,
    tile_range_for_bbox,
)
from gis_processor.handlers.toolbox_core import (
    ToolboxJob,
    expand_toolbox_inputs,
    finalize_toolbox_job,
    find_toolbox_files,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_quantized_mesh import (
    EXTENSION_NORMALS,
    EXTENSION_WATERMASK,
    MESH_GRID_SIZE,
    GeographicZoomPlan,
    build_quantized_mesh_layer_json,
    compute_bounding_sphere,
    compute_horizon_occlusion_point,
    encode_quantized_mesh_tile,
    geodetic_to_ecef,
    geographic_tile_bounds,
    geographic_tile_range,
    normals_from_gradients,
    plan_geographic_zoom_levels,
    sample_height_grid,
)
from gis_processor.handlers.toolbox_raster_common import (
    GDAL_ENV,
    RasterProbe,
    build_mosaic,
    format_nodata,
    probe_raster,
    write_directory_zip,
    write_mbtiles_from_tiles,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate

_LOGGER = get_logger(__name__)

TERRAIN_FORMATS: tuple[str, ...] = ("quantized_mesh", "terrain_rgb")
PACKAGES: tuple[str, ...] = ("directory", "mbtiles", "zip")
DEM_SUFFIXES: tuple[str, ...] = (".tif", ".tiff", ".img", ".dem", ".hgt", ".vrt")

DEFAULT_MIN_ZOOM = 0
DEFAULT_MAX_ZOOM = 14
MAX_PARAM_ZOOM = 18
MAX_WORKING_ZOOM = 22
MAX_INPUT_DEMS = 256
WORKING_MIN_PIXELS = 32.0
_MAX_DEM_GRID_PIXELS = 4_000_000
TERRAIN_DATASET_SRID = 4326
"""地形数据集沿用的坐标系（WGS84）；瓦片自身 CRS 见 summary.tileSrid。"""

_WGS84_A = 6378137.0
_WGS84_F = 1.0 / 298.257223563
_WGS84_E2 = _WGS84_F * (2.0 - _WGS84_F)
_FORMAT_ALIASES = {
    "quantized-mesh": "quantized_mesh",
    "quantizedmesh": "quantized_mesh",
    "quantized_mesh": "quantized_mesh",
    "terrain-rgb": "terrain_rgb",
    "terrainrgb": "terrain_rgb",
    "terrain_rgb": "terrain_rgb",
}


# ----------------------------------------------------------------------
# 参数解析
# ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TerrainParams:
    """``toolbox_terrain_tiles`` 的已校验参数。"""

    terrain_format: str
    min_zoom: int
    max_zoom: int
    vertex_normals: bool
    water_mask: bool
    output_package: str


def _first_param(params: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if name in params and params[name] is not None:
            return params[name]
    return None


def _bool_param(value: Any, *, label: str, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise HandlerError(f"参数 {label} 必须是布尔值 true/false，实际为 {value!r}")
    return value


def _zoom_param(value: Any, *, label: str, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise HandlerError(f"参数 {label} 必须是 0..{MAX_PARAM_ZOOM} 的整数，实际为 {value!r}")
    if value < 0 or value > MAX_PARAM_ZOOM:
        raise HandlerError(f"参数 {label}={value} 超出允许范围 0..{MAX_PARAM_ZOOM}")
    return int(value)


def parse_terrain_params(params: Any) -> TerrainParams:
    """解析并校验算子参数（先于任何输入物化与 GDAL 调用）。"""

    if not isinstance(params, Mapping):
        raise HandlerError("params_json 必须是 JSON 对象")
    raw_format = _first_param(params, "format")
    if raw_format is None:
        terrain_format = "quantized_mesh"
    elif not isinstance(raw_format, str) or not raw_format.strip():
        raise HandlerError("参数 format 必须是字符串，可选值：quantized_mesh / terrain_rgb")
    else:
        key = raw_format.strip().lower()
        if key not in _FORMAT_ALIASES:
            raise HandlerError(
                f"参数 format={raw_format!r} 非法，仅支持 quantized_mesh / terrain_rgb"
            )
        terrain_format = _FORMAT_ALIASES[key]
    min_zoom = _zoom_param(
        _first_param(params, "minZoom", "min_zoom"), label="minZoom", default=DEFAULT_MIN_ZOOM
    )
    max_zoom = _zoom_param(
        _first_param(params, "maxZoom", "max_zoom"), label="maxZoom", default=DEFAULT_MAX_ZOOM
    )
    if min_zoom > max_zoom:
        raise HandlerError(f"参数非法: minZoom={min_zoom} 不能大于 maxZoom={max_zoom}")
    vertex_normals = _bool_param(
        _first_param(params, "vertexNormals", "vertex_normals"),
        label="vertexNormals",
        default=True,
    )
    water_mask = _bool_param(
        _first_param(params, "waterMask", "water_mask"), label="waterMask", default=False
    )
    raw_package = _first_param(params, "outputPackage", "output_package")
    if raw_package is None:
        output_package = "directory"
    elif not isinstance(raw_package, str) or not raw_package.strip():
        raise HandlerError("参数 outputPackage 必须是字符串，可选值：directory / zip / mbtiles")
    else:
        output_package = raw_package.strip().lower()
        if output_package not in PACKAGES:
            raise HandlerError(
                f"参数 outputPackage={raw_package!r} 非法，仅支持 directory / zip / mbtiles"
            )
    return TerrainParams(
        terrain_format=terrain_format,
        min_zoom=min_zoom,
        max_zoom=max_zoom,
        vertex_normals=vertex_normals,
        water_mask=water_mask,
        output_package=output_package,
    )


# ----------------------------------------------------------------------
# 通用小工具
# ----------------------------------------------------------------------


def _layer_name(tb: ToolboxJob) -> str:
    for candidate in (
        tb.task_name,
        tb.target_dataset.name if tb.target_dataset is not None else None,
        tb.source_dataset.name if tb.source_dataset is not None else None,
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return f"terrain-{tb.job_id}"


def _layer_id(tb: ToolboxJob) -> int:
    """``terrain_tiles.build_layer_json`` 需要的正整数图层 ID。"""

    if tb.target_dataset is not None:
        return int(tb.target_dataset.id)
    if tb.source_dataset is not None:
        return int(tb.source_dataset.id)
    return max(1, int(tb.job_id))


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    except OSError as exc:
        raise HandlerError(f"写出 {path.name} 失败: {exc}") from exc


def _mbtiles_bounds(bbox: Sequence[float]) -> str:
    return ",".join(f"{float(value):.10f}" for value in bbox)


def _grid_triangles(size: int) -> np.ndarray:
    """规则网格（行自南向北、列自西向东）的逆时针三角形索引。"""

    rows, cols = np.meshgrid(
        np.arange(size - 1, dtype=np.int64), np.arange(size - 1, dtype=np.int64), indexing="ij"
    )
    a = rows * size + cols
    b = a + 1
    c = a + size
    d = c + 1
    triangles = np.empty(((size - 1) * (size - 1) * 2, 3), dtype=np.int64)
    triangles[0::2] = np.stack([a.reshape(-1), b.reshape(-1), c.reshape(-1)], axis=1)
    triangles[1::2] = np.stack([b.reshape(-1), d.reshape(-1), c.reshape(-1)], axis=1)
    return triangles


def _grid_edge_indices(size: int) -> dict[str, np.ndarray]:
    """返回南→北/西→东有序的四条边顶点索引（顶点编号 = 行*size + 列，行自南向北）。"""

    rows = np.arange(size, dtype=np.int64)
    columns = np.arange(size, dtype=np.int64)
    return {
        "west": rows * size,
        "east": rows * size + (size - 1),
        "south": columns,
        "north": (size - 1) * size + columns,
    }


# ----------------------------------------------------------------------
# 算子
# ----------------------------------------------------------------------


class ToolboxTerrainTilesHandler(JobHandler):
    """DEM 地形切片算子（``toolbox_terrain_tiles``，重型队列）。"""

    job_type = "toolbox_terrain_tiles"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """校验参数 → DEM 物化/镶嵌 → 切片 → 打包 → ``finalize_toolbox_job``。"""

        raw_params = ctx.job.params_json
        if not isinstance(raw_params, Mapping):
            raise HandlerError("params_json 必须是 JSON 对象")
        params = parse_terrain_params(raw_params)
        tb = resolve_toolbox_job(ctx)
        ctx.report_progress(4)
        roots = expand_toolbox_inputs(ctx, tb)
        files = find_toolbox_files(roots, DEM_SUFFIXES)
        if not files:
            raise HandlerError(
                "未在输入路径中找到 DEM 文件（支持 .tif/.tiff/.img/.dem/.hgt/.vrt）；"
                "请检查 inputPaths 是否包含 DEM 文件、目录或包含 DEM 的 ZIP"
            )
        if len(files) > MAX_INPUT_DEMS:
            raise HandlerError(
                f"输入 DEM 数量 {len(files)} 超过上限 {MAX_INPUT_DEMS}，请拆分任务后重试"
            )
        warnings: list[str] = []
        if params.terrain_format == "terrain_rgb" and (
            _first_param(raw_params, "vertexNormals", "vertex_normals") is True
            or _first_param(raw_params, "waterMask", "water_mask") is True
        ):
            warnings.append(
                "vertexNormals / waterMask 仅适用于 quantized_mesh；"
                "terrain_rgb 输出未包含法线或水体掩膜"
            )
        ctx.check_cancelled()

        work_dir = ctx.scratch_dir / "terrain"
        if work_dir.exists():
            shutil.rmtree(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        if len(files) == 1:
            dem_path = files[0]
            probe = probe_raster(ctx, dem_path, label="DEM")
            warnings.extend(probe.warnings)
        else:
            dem_path = work_dir / "dem_mosaic.tif"
            probe = build_mosaic(
                ctx,
                files,
                dem_path,
                resampling="bilinear",
                label="DEM",
                warnings=warnings,
            )
            warnings.extend(probe.warnings)
            warnings.append(f"已将 {len(files)} 个输入 DEM 镶嵌为一个高程栅格（bilinear）")
        ctx.report_progress(16)
        if probe.bbox is None:  # pragma: no cover - probe_raster 已校验
            raise HandlerError("DEM 缺少有效的 WGS84 范围")
        if params.terrain_format == "quantized_mesh":
            tile_plan = plan_geographic_zoom_levels(
                probe.bbox,
                min_zoom=params.min_zoom,
                max_zoom=params.max_zoom,
                zoom_limit=int(ctx.settings.max_terrain_zoom),
                max_tiles=int(ctx.settings.max_terrain_tiles),
            )
            warnings.extend(tile_plan.warnings)
            for message in tile_plan.warnings:
                _LOGGER.warning("toolbox_terrain.zoom_warning", jobId=tb.job_id, message=message)
            return self._run_quantized_mesh(
                ctx,
                tb,
                params,
                probe,
                dem_path,
                work_dir,
                tile_plan,
                len(files),
                warnings,
            )
        rgb_plan = plan_zoom_levels(
            probe.bbox,
            min_zoom=params.min_zoom,
            max_zoom=params.max_zoom,
            zoom_limit=int(ctx.settings.max_terrain_zoom),
            max_tiles=int(ctx.settings.max_terrain_tiles),
        )
        warnings.extend(rgb_plan.warnings)
        for message in rgb_plan.warnings:
            _LOGGER.warning("toolbox_terrain.zoom_warning", jobId=tb.job_id, message=message)
        return self._run_terrain_rgb(
            ctx,
            tb,
            params,
            probe,
            dem_path,
            work_dir,
            rgb_plan,
            len(files),
            warnings,
        )

    # ------------------------------------------------------------------
    # Terrain-RGB
    # ------------------------------------------------------------------

    def _run_terrain_rgb(
        self,
        ctx: JobContext,
        tb: ToolboxJob,
        params: TerrainParams,
        probe: RasterProbe,
        dem_path: Path,
        work_dir: Path,
        plan: Any,
        input_count: int,
        warnings: list[str],
    ) -> DatasetUpdate:
        bbox = probe.bbox
        assert bbox is not None
        ctx.check_cancelled()

        working_zoom = max(
            plan.max_zoom,
            fitting_zoom_for_bbox(bbox, min_pixels=WORKING_MIN_PIXELS, max_zoom=MAX_WORKING_ZOOM),
        )
        tile_bounds = tile_range_for_bbox(bbox, working_zoom)
        grid_width = tile_bounds.columns * TILE_SIZE
        grid_height = tile_bounds.rows * TILE_SIZE
        grid_extent = tile_grid_extent(tile_bounds)
        minx, miny, maxx, maxy = grid_extent

        warped = work_dir / "warped_3857.tif"
        warp_command = [
            "gdalwarp",
            "-overwrite",
            "-t_srs",
            "EPSG:3857",
            "-r",
            "bilinear",
            "-of",
            "GTiff",
            "-ot",
            "Float32",
            "-b",
            "1",
            "-dstnodata",
            format_nodata(DEFAULT_TILE_NODATA),
        ]
        if probe.nodata is not None:
            warp_command.extend(["-srcnodata", format_nodata(probe.nodata)])
        warp_command.extend(
            [
                "-te",
                f"{minx:.6f}",
                f"{miny:.6f}",
                f"{maxx:.6f}",
                f"{maxy:.6f}",
                "-ts",
                str(grid_width),
                str(grid_height),
                "-co",
                "COMPRESS=DEFLATE",
                str(dem_path),
                str(warped),
            ]
        )
        ctx.report_progress(24)
        ctx.run_gdal(warp_command, extra_env=GDAL_ENV)
        ctx.report_progress(32)
        ctx.check_cancelled()

        raw_bin = work_dir / "dem.bin"
        ctx.run_gdal(
            [
                "gdal_translate",
                "-of",
                "ENVI",
                "-ot",
                "Float32",
                "-b",
                "1",
                str(warped),
                str(raw_bin),
            ],
            extra_env=GDAL_ENV,
        )
        grid = read_envi_float32(raw_bin, expected_width=grid_width, expected_height=grid_height)
        stats = compute_elevation_stats(grid, nodata=DEFAULT_TILE_NODATA)
        valid_bounds = compute_valid_bounds(
            grid, grid_width, grid_height, nodata=DEFAULT_TILE_NODATA
        )
        if (
            stats.valid_count == 0
            or valid_bounds is None
            or stats.minimum is None
            or stats.maximum is None
            or stats.mean is None
        ):
            raise HandlerError(
                "重采样后的 DEM 不包含任何有效高程像元（全部为 NoData/NaN），无法生成地形瓦片"
            )
        ctx.report_progress(40)
        ctx.check_cancelled()

        if params.output_package == "directory":
            tile_root = tb.output_dir
        else:
            tile_root = work_dir / "terrain_out"
            if tile_root.exists():
                shutil.rmtree(tile_root)
            tile_root.mkdir(parents=True, exist_ok=True)

        total_tiles = plan.tile_count
        written = 0
        for zoom in range(plan.min_zoom, plan.max_zoom + 1):
            zoom_range = tile_range_for_bbox(bbox, zoom)
            for tile_x, tile_y in zoom_range.iter_tiles():
                ctx.check_cancelled()
                png = encode_terrain_tile_png(
                    grid,
                    grid_width,
                    grid_height,
                    zoom=zoom,
                    max_zoom=working_zoom,
                    tile_x=tile_x,
                    tile_y=tile_y,
                    grid_x_min=tile_bounds.x_min,
                    grid_y_min=tile_bounds.y_min,
                    nodata=DEFAULT_TILE_NODATA,
                    valid_bounds=valid_bounds,
                )
                tile_path = tile_root / str(zoom) / str(tile_x) / f"{tile_y}.png"
                tile_path.parent.mkdir(parents=True, exist_ok=True)
                tile_path.write_bytes(png)
                written += 1
                if total_tiles > 0:
                    ctx.report_progress(min(78, 40 + int(38 * written / total_tiles)))
        if written != total_tiles:
            raise HandlerError(
                f"地形瓦片生成数量与计划不一致: 计划 {total_tiles} 张，实际 {written} 张"
            )
        ctx.check_cancelled()

        min_elevation = round(stats.minimum, 4)
        max_elevation = round(stats.maximum, 4)
        mean_elevation = round(stats.mean, 4)
        center_lng = (bbox[0] + bbox[2]) / 2.0
        center_lat = (bbox[1] + bbox[3]) / 2.0
        layer = build_layer_json(
            dataset_id=_layer_id(tb),
            name=_layer_name(tb),
            bbox=bbox,
            center_lng=center_lng,
            center_lat=center_lat,
            center_alt=mean_elevation,
            min_zoom=plan.min_zoom,
            max_zoom=plan.max_zoom,
            min_elevation=min_elevation,
            max_elevation=max_elevation,
            mean_elevation=mean_elevation,
        )
        layer["generator"] = "toolbox_terrain_tiles"
        _write_json(tile_root / "layer.json", layer)
        ctx.report_progress(80)

        tiles_per_zoom = {
            str(zoom): plan.tiles_per_zoom[zoom]
            for zoom in range(plan.min_zoom, plan.max_zoom + 1)
            if plan.tiles_per_zoom.get(zoom, 0) > 0
        }
        summary: dict[str, Any] = {
            "format": "terrain_rgb",
            "terrainFormat": "terrain_rgb",
            "outputFormat": "png",
            "outputPackage": params.output_package,
            "minZoom": plan.min_zoom,
            "maxZoom": plan.max_zoom,
            "requestedMinZoom": params.min_zoom,
            "requestedMaxZoom": params.max_zoom,
            "tileCount": total_tiles,
            "tilesPerZoom": tiles_per_zoom,
            "tileFormat": "png",
            "tileSize": TILE_SIZE,
            "tileScheme": "xyz",
            "projection": "EPSG:3857",
            "tileSrid": 3857,
            "encoder": "terrain-rgb",
            "extensions": [],
            "vertexNormals": False,
            "waterMask": False,
            "elevationEncoding": terrain_encoding_metadata(),
            "elevationRange": {
                "min": min_elevation,
                "max": max_elevation,
                "mean": mean_elevation,
                "unit": "meters",
            },
            "minElevation": min_elevation,
            "maxElevation": max_elevation,
            "meanElevation": mean_elevation,
            "rasterZoom": working_zoom,
            "rasterWidth": grid_width,
            "rasterHeight": grid_height,
            "sourceSrid": probe.srid,
            "inputCount": input_count,
            "srid": TERRAIN_DATASET_SRID,
            "bbox": [float(value) for value in bbox],
            "layerJson": "layer.json",
            "cesiumDirectReadable": False,
            "georeferenced": True,
        }
        if probe.srid is not None:
            tile_resolution = round(
                maxzoom_ground_resolution(plan.max_zoom)
                * max(0.0, math.cos(math.radians(center_lat))),
                4,
            )
            summary["tileResolution"] = tile_resolution
        primary = "layer.json" if params.output_package == "directory" else ""
        if params.output_package == "zip":
            zip_path = tb.output_dir / "terrain.zip"
            file_count, member_bytes = write_directory_zip(tile_root, zip_path)
            primary = "terrain.zip"
            summary["zipMemberCount"] = file_count
            summary["zipMemberBytes"] = member_bytes
            summary["cesiumDirectReadable"] = False
            warnings.append("ZIP 为打包形式；Cesium 需解压后按 layer.json 发布")
        elif params.output_package == "mbtiles":
            metadata_rows = {
                "name": _layer_name(tb),
                "format": "png",
                "bounds": _mbtiles_bounds(bbox),
                "center": f"{center_lng:.10f},{center_lat:.10f},{plan.max_zoom}",
                "minzoom": str(plan.min_zoom),
                "maxzoom": str(plan.max_zoom),
                "type": "baselayer",
                "version": "1.0.0",
                "description": (
                    "Terrain-RGB (Mapbox encoding) elevation tiles generated by "
                    "gis-processor toolbox_terrain_tiles; stored as TMS rows per MBTiles spec."
                ),
                "generator": "toolbox_terrain_tiles",
                "terrainFormat": "terrain_rgb",
                "tileFormat": "png",
                "tileSize": str(TILE_SIZE),
                "projection": "EPSG:3857",
                "scheme": "tms",
                "encoding": "mapbox-terrain-rgb",
                "tileCount": str(total_tiles),
                "tilesPerZoom": json.dumps(tiles_per_zoom),
                "elevationRange": json.dumps(
                    {"min": min_elevation, "max": max_elevation, "mean": mean_elevation}
                ),
                "layerJson": json.dumps(layer, ensure_ascii=False, separators=(",", ":")),
            }
            stats_mb = write_mbtiles_from_tiles(
                tile_root,
                tb.output_dir / "terrain.mbtiles",
                metadata=metadata_rows,
                tile_extension="png",
                source_scheme="xyz",
            )
            if stats_mb.tile_count != total_tiles:
                raise HandlerError(
                    f"MBTiles 写入瓦片数 {stats_mb.tile_count} 与生成瓦片数 {total_tiles} 不一致"
                )
            primary = "terrain.mbtiles"
            summary["mbtilesBytes"] = stats_mb.total_bytes
            warnings.append(
                "MBTiles 为单文件打包格式，Cesium / 自定义 Terrain-RGB 客户端不能按 URL 模板"
                "直接读取；请解包或通过支持 MBTiles 的服务发布（tiles 表行号已按 TMS 存储，"
                "layer.json 已写入 metadata.layerJson）"
            )
        elif params.output_package != "directory":  # pragma: no cover
            raise HandlerError(f"不支持的 outputPackage={params.output_package!r}")

        summary["primaryFile"] = primary
        ctx.report_progress(84)
        _LOGGER.info(
            "toolbox_terrain.rgb_completed",
            jobId=tb.job_id,
            package=params.output_package,
            tileCount=total_tiles,
            minZoom=plan.min_zoom,
            maxZoom=plan.max_zoom,
        )
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=bbox,
            srid=TERRAIN_DATASET_SRID,
            warnings=list(dict.fromkeys(warnings)),
            primary_file=primary,
        )

    # ------------------------------------------------------------------
    # Quantized-Mesh
    # ------------------------------------------------------------------

    def _run_quantized_mesh(
        self,
        ctx: JobContext,
        tb: ToolboxJob,
        params: TerrainParams,
        probe: RasterProbe,
        dem_path: Path,
        work_dir: Path,
        plan: GeographicZoomPlan,
        input_count: int,
        warnings: list[str],
    ) -> DatasetUpdate:
        bbox = probe.bbox
        assert bbox is not None
        ctx.check_cancelled()
        grid_n = MESH_GRID_SIZE
        max_zoom = plan.max_zoom
        leaf_span = 1 << max_zoom
        step = (180.0 / leaf_span) / (grid_n - 1)
        step_rad = math.radians(step)

        # 把 DEM 重投影到覆盖自身 WGS84 bbox 的 EPSG:4326 采样网格：像元数与源栅格相当
        # （超大 DEM 等比缩小到上限）。瓦片顶点通过双线性/最近夹紧采样该网格，因此即使
        # DEM 小于最高层级的一个网格间距，也能采样到真实高程而不是整块 NoData。
        total_pixels = probe.width * probe.height
        scale_factor = min(1.0, math.sqrt(_MAX_DEM_GRID_PIXELS / max(1, total_pixels)))
        grid_width = max(1, round(probe.width * scale_factor))
        grid_height = max(1, round(probe.height * scale_factor))
        west, south, east, north = bbox
        warped = work_dir / "dem_4326_grid.tif"
        warp_command = [
            "gdalwarp",
            "-overwrite",
            "-t_srs",
            "EPSG:4326",
            "-r",
            "bilinear",
            "-of",
            "GTiff",
            "-ot",
            "Float32",
            "-b",
            "1",
            "-dstnodata",
            format_nodata(DEFAULT_TILE_NODATA),
        ]
        if probe.nodata is not None:
            warp_command.extend(["-srcnodata", format_nodata(probe.nodata)])
        warp_command.extend(
            [
                "-te",
                f"{west:.10f}",
                f"{south:.10f}",
                f"{east:.10f}",
                f"{north:.10f}",
                "-ts",
                str(grid_width),
                str(grid_height),
                "-co",
                "COMPRESS=DEFLATE",
                str(dem_path),
                str(warped),
            ]
        )
        ctx.report_progress(22)
        ctx.run_gdal(warp_command, extra_env=GDAL_ENV)
        ctx.report_progress(30)
        ctx.check_cancelled()

        raw_bin = work_dir / "dem_grid.bin"
        ctx.run_gdal(
            [
                "gdal_translate",
                "-of",
                "ENVI",
                "-ot",
                "Float32",
                "-b",
                "1",
                str(warped),
                str(raw_bin),
            ],
            extra_env=GDAL_ENV,
        )
        grid = read_envi_float32(raw_bin, expected_width=grid_width, expected_height=grid_height)
        heights = np.asarray(grid, dtype=np.float64).reshape(grid_height, grid_width)
        valid_mask = np.isfinite(heights) & (heights != DEFAULT_TILE_NODATA)
        valid_values = heights[valid_mask]
        if valid_values.size == 0:
            raise HandlerError(
                "重采样后的 DEM 不包含任何有效高程像元（全部为 NoData/NaN），"
                "无法生成 Quantized-Mesh 地形瓦片"
            )
        min_elevation_global = float(valid_values.min())
        max_elevation_global = float(valid_values.max())
        mean_elevation_global = float(valid_values.mean())
        ctx.report_progress(38)
        ctx.check_cancelled()

        triangles = _grid_triangles(grid_n)
        edges = _grid_edge_indices(grid_n)
        axis = np.round(np.arange(grid_n, dtype=np.float64) * 32767.0 / (grid_n - 1)).astype(
            np.int64
        )
        u_values = np.tile(axis, grid_n)
        v_values = np.repeat(axis, grid_n)
        row_south_to_north = (grid_n - 1) - np.arange(grid_n, dtype=np.int64)
        ctx.report_progress(42)
        ctx.check_cancelled()

        if params.output_package == "directory":
            tile_root = tb.output_dir
        else:
            tile_root = work_dir / "terrain_out"
            if tile_root.exists():
                shutil.rmtree(tile_root)
            tile_root.mkdir(parents=True, exist_ok=True)

        if params.water_mask:
            warnings.append(
                "waterMask=true：未提供水体数据，所有瓦片按全陆地编码 watermask 扩展"
                "（单字节 0，符合 Quantized-Mesh 规范）"
            )

        total_tiles = plan.tile_count
        written = 0
        filled_vertex_count = 0
        for zoom in range(plan.min_zoom, plan.max_zoom + 1):
            zoom_range = geographic_tile_range(bbox, zoom)
            scale = 1 << (max_zoom - zoom)
            for tile_x, tile_y in zoom_range.iter_tiles():
                ctx.check_cancelled()
                tms_y = (1 << zoom) - 1 - tile_y
                k_base = tile_x * (grid_n - 1) * scale
                l_base = tile_y * (grid_n - 1) * scale
                k_idx = k_base + np.arange(grid_n, dtype=np.int64) * scale
                l_idx = l_base + row_south_to_north * scale
                lon_values = -180.0 + k_idx.astype(np.float64) * step
                lat_values = 90.0 - l_idx.astype(np.float64) * step
                lon_grid = lon_values[None, :]
                lat_grid = lat_values[:, None]
                sub_filled, outside_mask = sample_height_grid(
                    heights,
                    valid_mask,
                    bbox,
                    lon_grid,
                    lat_grid,
                    fallback=min_elevation_global,
                )
                filled_vertex_count += int(np.count_nonzero(outside_mask))

                tile_bounds = geographic_tile_bounds(zoom, tile_x, tile_y)
                tile_min_h = float(sub_filled.min())
                tile_max_h = float(sub_filled.max())
                height_span = tile_max_h - tile_min_h
                if height_span <= 1e-9:
                    heights_q = np.zeros(grid_n * grid_n, dtype=np.int64)
                else:
                    heights_q = np.round(
                        (sub_filled.reshape(-1) - tile_min_h) / height_span * 32767.0
                    ).astype(np.int64)
                    np.clip(heights_q, 0, 32767, out=heights_q)

                lon_mid = (tile_bounds[0] + tile_bounds[2]) / 2.0
                lat_mid = (tile_bounds[1] + tile_bounds[3]) / 2.0
                mean_h = float(sub_filled.mean())
                center_ecef = geodetic_to_ecef(lon_mid, lat_mid, mean_h)
                positions = geodetic_to_ecef(lon_grid, lat_grid, sub_filled).reshape(-1, 3)
                sphere_center, sphere_radius = compute_bounding_sphere(positions)
                horizon_point = compute_horizon_occlusion_point(positions, center_ecef)

                normals_flat: np.ndarray | None = None
                if params.vertex_normals:
                    lon_east = (-180.0 + (k_idx + 1).astype(np.float64) * step)[None, :]
                    lon_west = (-180.0 + (k_idx - 1).astype(np.float64) * step)[None, :]
                    lat_north = (90.0 - (l_idx - 1).astype(np.float64) * step)[:, None]
                    lat_south = (90.0 - (l_idx + 1).astype(np.float64) * step)[:, None]
                    h_east, _ = sample_height_grid(
                        heights, valid_mask, bbox, lon_east, lat_grid, fallback=min_elevation_global
                    )
                    h_west, _ = sample_height_grid(
                        heights, valid_mask, bbox, lon_west, lat_grid, fallback=min_elevation_global
                    )
                    h_north, _ = sample_height_grid(
                        heights,
                        valid_mask,
                        bbox,
                        lon_grid,
                        lat_north,
                        fallback=min_elevation_global,
                    )
                    h_south, _ = sample_height_grid(
                        heights,
                        valid_mask,
                        bbox,
                        lon_grid,
                        lat_south,
                        fallback=min_elevation_global,
                    )
                    lat_rad = np.radians(lat_grid)
                    sin_lat = np.sin(lat_rad)
                    cos_lat = np.cos(lat_rad)
                    prime_vertical = _WGS84_A / np.sqrt(1.0 - _WGS84_E2 * sin_lat * sin_lat)
                    meridional = (
                        _WGS84_A
                        * (1.0 - _WGS84_E2)
                        / np.power(1.0 - _WGS84_E2 * sin_lat * sin_lat, 1.5)
                    )
                    dx_m = np.maximum(step_rad * prime_vertical * cos_lat, 1.0)
                    dy_m = np.maximum(step_rad * meridional, 1.0)
                    normals = normals_from_gradients(
                        lon_grid,
                        lat_grid,
                        (h_east - h_west) / (2.0 * dx_m),
                        (h_north - h_south) / (2.0 * dy_m),
                    )
                    normals_flat = normals.reshape(-1, 3)

                try:
                    payload = encode_quantized_mesh_tile(
                        u=u_values,
                        v=v_values,
                        height=heights_q,
                        triangles=triangles,
                        edge_indices=edges,
                        center_ecef=center_ecef,
                        min_height=tile_min_h,
                        max_height=tile_max_h,
                        bounding_sphere_center=sphere_center,
                        bounding_sphere_radius=sphere_radius,
                        horizon_occlusion_point=horizon_point,
                        normals=normals_flat,
                        water_mask=0 if params.water_mask else None,
                        compress=True,
                    )
                except (ValueError, TypeError) as exc:
                    raise HandlerError(
                        f"编码 Quantized-Mesh 瓦片 {zoom}/{tile_x}/{tms_y} 失败: {exc}"
                    ) from exc
                tile_path = tile_root / str(zoom) / str(tile_x) / f"{tms_y}.terrain"
                tile_path.parent.mkdir(parents=True, exist_ok=True)
                tile_path.write_bytes(payload)
                written += 1
                if total_tiles > 0:
                    ctx.report_progress(min(80, 42 + int(38 * written / total_tiles)))
        if written != total_tiles:
            raise HandlerError(
                f"Quantized-Mesh 瓦片生成数量与计划不一致: 计划 {total_tiles} 张，实际 {written} 张"
            )
        ctx.check_cancelled()

        extensions: list[str] = []
        if params.vertex_normals:
            extensions.append(EXTENSION_NORMALS)
        if params.water_mask:
            extensions.append(EXTENSION_WATERMASK)
        available: dict[int, list[tuple[int, int, int, int]]] = {}
        for zoom in range(plan.min_zoom, plan.max_zoom + 1):
            zoom_range = geographic_tile_range(bbox, zoom)
            tms_min, tms_max, _ = zoom_range.tms_bounds()
            available[zoom] = [(zoom_range.x_min, tms_min, zoom_range.x_max, tms_max)]
        center_lng = (bbox[0] + bbox[2]) / 2.0
        center_lat = (bbox[1] + bbox[3]) / 2.0
        layer = build_quantized_mesh_layer_json(
            name=_layer_name(tb),
            bbox=bbox,
            min_zoom=plan.min_zoom,
            max_zoom=plan.max_zoom,
            available=available,
            extensions=extensions,
            center=[center_lng, center_lat, round(mean_elevation_global, 4)],
            description=(
                "Quantized-Mesh 1.0 terrain (EPSG:4326 geographic tiling, TMS y) generated "
                "by gis-processor toolbox_terrain_tiles."
            ),
        )
        layer["generator"] = "toolbox_terrain_tiles"
        layer["elevationRange"] = {
            "min": round(min_elevation_global, 4),
            "max": round(max_elevation_global, 4),
            "mean": round(mean_elevation_global, 4),
            "unit": "meters",
        }
        _write_json(tile_root / "layer.json", layer)
        ctx.report_progress(82)

        tiles_per_zoom = {
            str(zoom): plan.tiles_per_zoom[zoom]
            for zoom in range(plan.min_zoom, plan.max_zoom + 1)
            if plan.tiles_per_zoom.get(zoom, 0) > 0
        }
        summary: dict[str, Any] = {
            "format": "quantized_mesh",
            "terrainFormat": "quantized_mesh",
            "outputFormat": "terrain",
            "outputPackage": params.output_package,
            "minZoom": plan.min_zoom,
            "maxZoom": plan.max_zoom,
            "requestedMinZoom": params.min_zoom,
            "requestedMaxZoom": params.max_zoom,
            "tileCount": total_tiles,
            "tilesPerZoom": tiles_per_zoom,
            "tileFormat": "terrain",
            "tileExtension": "terrain",
            "tileScheme": "tms",
            "projection": "EPSG:4326",
            "tileSrid": 4326,
            "encoder": "quantized-mesh-1.0",
            "extensions": extensions,
            "vertexNormals": params.vertex_normals,
            "waterMask": params.water_mask,
            "gridSize": grid_n,
            "vertexCountPerTile": grid_n * grid_n,
            "triangleCountPerTile": 2 * (grid_n - 1) * (grid_n - 1),
            "elevationRange": {
                "min": round(min_elevation_global, 4),
                "max": round(max_elevation_global, 4),
                "mean": round(mean_elevation_global, 4),
            },
            "noData": DEFAULT_TILE_NODATA,
            "filledVertexCount": filled_vertex_count,
            "rasterWidth": grid_width,
            "rasterHeight": grid_height,
            "samplingStepDegrees": step,
            "sourceSrid": probe.srid,
            "inputCount": input_count,
            "srid": TERRAIN_DATASET_SRID,
            "bbox": [float(value) for value in bbox],
            "layerJson": "layer.json",
            "cesiumDirectReadable": params.output_package == "directory",
            "georeferenced": True,
        }
        if filled_vertex_count > 0:
            warnings.append(
                f"Quantized-Mesh 采样中有 {filled_vertex_count} 个顶点不在 DEM 有效像元的双线性"
                "覆盖范围内，已按最近边缘像元高程夹紧填充（最近像元也无效时回退为全局最小"
                f"高程 {round(min_elevation_global, 4)} m）"
            )

        primary = "layer.json" if params.output_package == "directory" else ""
        if params.output_package == "zip":
            zip_path = tb.output_dir / "terrain.zip"
            file_count, member_bytes = write_directory_zip(tile_root, zip_path)
            primary = "terrain.zip"
            summary["zipMemberCount"] = file_count
            summary["zipMemberBytes"] = member_bytes
            summary["cesiumDirectReadable"] = False
            warnings.append("ZIP 为打包形式；Cesium 需解压后以 layer.json 所在目录为根发布")
        elif params.output_package == "mbtiles":
            metadata_rows = {
                "name": _layer_name(tb),
                "format": "quantized-mesh-1.0",
                "bounds": _mbtiles_bounds(bbox),
                "center": f"{center_lng:.10f},{center_lat:.10f},{plan.max_zoom}",
                "minzoom": str(plan.min_zoom),
                "maxzoom": str(plan.max_zoom),
                "type": "baselayer",
                "version": "1.0.0",
                "description": (
                    "Quantized-Mesh 1.0 terrain (EPSG:4326 TMS tiles) generated by "
                    "gis-processor toolbox_terrain_tiles; layer.json is stored in "
                    "metadata.layerJson."
                ),
                "generator": "toolbox_terrain_tiles",
                "terrainFormat": "quantized_mesh",
                "tileFormat": "terrain",
                "projection": "EPSG:4326",
                "scheme": "tms",
                "extensions": ",".join(extensions),
                "tileCount": str(total_tiles),
                "tilesPerZoom": json.dumps(tiles_per_zoom),
                "elevationRange": json.dumps(
                    {
                        "min": round(min_elevation_global, 4),
                        "max": round(max_elevation_global, 4),
                        "mean": round(mean_elevation_global, 4),
                    }
                ),
                "layerJson": json.dumps(layer, ensure_ascii=False, separators=(",", ":")),
            }
            stats_mb = write_mbtiles_from_tiles(
                tile_root,
                tb.output_dir / "terrain.mbtiles",
                metadata=metadata_rows,
                tile_extension="terrain",
                source_scheme="tms",
                tile_grid="geographic",
            )
            if stats_mb.tile_count != total_tiles:
                raise HandlerError(
                    f"MBTiles 写入瓦片数 {stats_mb.tile_count} 与生成瓦片数 {total_tiles} 不一致"
                )
            primary = "terrain.mbtiles"
            summary["mbtilesBytes"] = stats_mb.total_bytes
            warnings.append(
                "MBTiles 为单文件打包格式，Cesium 不能直接按 URL 模板读取；请解包为 "
                "layer.json + {z}/{x}/{y}.terrain 后发布，或通过支持 MBTiles 的服务发布"
                "（tiles 表行号为 TMS，layer.json 已写入 metadata.layerJson）"
            )
        elif params.output_package != "directory":  # pragma: no cover
            raise HandlerError(f"不支持的 outputPackage={params.output_package!r}")

        summary["primaryFile"] = primary
        ctx.report_progress(84)
        _LOGGER.info(
            "toolbox_terrain.quantized_mesh_completed",
            jobId=tb.job_id,
            package=params.output_package,
            tileCount=total_tiles,
            minZoom=plan.min_zoom,
            maxZoom=plan.max_zoom,
            extensions=extensions,
            gridSize=grid_n,
            filledVertices=filled_vertex_count,
        )
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=bbox,
            srid=TERRAIN_DATASET_SRID,
            warnings=list(dict.fromkeys(warnings)),
            primary_file=primary,
        )


__all__ = [
    "DEFAULT_MAX_ZOOM",
    "DEFAULT_MIN_ZOOM",
    "DEM_SUFFIXES",
    "PACKAGES",
    "TERRAIN_DATASET_SRID",
    "TERRAIN_FORMATS",
    "TerrainParams",
    "ToolboxTerrainTilesHandler",
    "parse_terrain_params",
]
