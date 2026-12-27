package com.gis.console.service.gis;

import com.gis.console.entity.gis.vo.ToolboxToolView;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/** 数据工坊标准工具目录（统一维护 6 大领域 20 类单职责处理工具的元数据与默认参数）。 */
public final class ToolboxCatalog {

  // ---- 栅格与影像处理 ----
  public static final String IMAGERY_TILES = "toolbox_imagery_tiles";
  public static final String IMAGERY_MOSAIC = "toolbox_imagery_mosaic";
  public static final String IMAGERY_CLIP = "toolbox_imagery_clip";
  public static final String IMAGERY_NODATA = "toolbox_imagery_nodata";

  // ---- 地形数据处理 ----
  public static final String TERRAIN_TILES = "toolbox_terrain_tiles";
  public static final String TERRAIN_MOSAIC = "toolbox_terrain_mosaic";
  public static final String DEM_CONTOUR = "toolbox_dem_contour";

  // ---- 矢量数据处理 ----
  public static final String VECTOR_TILES = "toolbox_vector_tiles";
  public static final String VECTOR_SIMPLIFY = "toolbox_vector_simplify";

  // ---- 三维数据与模型切片 ----
  public static final String WHITE_MODEL_3DTILES = "toolbox_white_model_3dtiles";
  public static final String MODEL_TO_3DTILES = "toolbox_model_to_3dtiles";
  public static final String MODEL_CONVERT = "toolbox_model_convert";
  public static final String POINTCLOUD_3DTILES = "toolbox_pointcloud_3dtiles";
  public static final String OSGB_3DTILES = "toolbox_osgb_3dtiles";

  // ---- 瓦片与模型后处理 ----
  public static final String TILES3D_TRANSFORM = "toolbox_3dtiles_transform";
  public static final String TILES3D_MERGE = "toolbox_3dtiles_merge";
  public static final String TILES3D_COMPRESS = "toolbox_3dtiles_compress";

  // ---- 通用工具 ----
  public static final String REPROJECT = "toolbox_reproject";
  public static final String FORMAT_CONVERT = "toolbox_format_convert";
  public static final String TILES_PACKAGE = "toolbox_tiles_package";

  private static final List<ToolboxToolView> TOOLS =
      List.of(
          // 1. 栅格与影像处理
          new ToolboxToolView(
              IMAGERY_TILES,
              "影像切片",
              "imagery",
              "栅格与影像处理",
              "imagery",
              "将单幅栅格影像切分为指定级别与格式的瓦片目录、MBTiles 或 ZIP 包。",
              List.of("workspace", "dataset"),
              List.of("tif", "tiff", "img", "jp2", "vrt"),
              false,
              orderedMap(
                  "minZoom", 0,
                  "maxZoom", 16,
                  "format", "png",
                  "outputPackage", "directory",
                  "resampling", "bilinear")),
          new ToolboxToolView(
              IMAGERY_MOSAIC,
              "影像镶嵌",
              "imagery",
              "栅格与影像处理",
              "imagery",
              "将多幅相邻栅格影像拼接合并为一幅完整影像，支持输出 GeoTIFF 或云优化格式。",
              List.of("workspace"),
              List.of("tif", "tiff", "img", "jp2", "vrt"),
              true,
              orderedMap(
                  "outputFormat", "geotiff",
                  "resampling", "bilinear")),
          new ToolboxToolView(
              IMAGERY_CLIP,
              "影像裁剪",
              "imagery",
              "栅格与影像处理",
              "imagery",
              "按指定的范围边界文件裁剪栅格影像，仅保留目标区域内的像元。",
              List.of("workspace", "dataset"),
              List.of("tif", "tiff", "img", "jp2", "vrt"),
              false,
              orderedMap(
                  "clipGeoJsonPath", "",
                  "outputFormat", "geotiff",
                  "cropToCutline", true)),
          new ToolboxToolView(
              IMAGERY_NODATA,
              "影像去黑边",
              "imagery",
              "栅格与影像处理",
              "imagery",
              "识别并清除影像四周的无效黑边或纯色背景区域，可选生成透明通道。",
              List.of("workspace", "dataset"),
              List.of("tif", "tiff", "img", "jp2"),
              false,
              orderedMap(
                  "nodataValue", 0, "tolerance", 5, "outputFormat", "geotiff", "addAlpha", true)),
          // 2. 地形数据处理
          new ToolboxToolView(
              TERRAIN_TILES,
              "地形切片",
              "terrain",
              "地形数据处理",
              "terrain",
              "将单幅高程 DEM 切分为 Quantized-Mesh 或 Terrain-RGB 地形瓦片。",
              List.of("workspace", "dataset"),
              List.of("tif", "tiff", "img", "dem", "hgt"),
              false,
              orderedMap(
                  "format",
                  "quantized_mesh",
                  "minZoom",
                  0,
                  "maxZoom",
                  14,
                  "vertexNormals",
                  true,
                  "waterMask",
                  false,
                  "outputPackage",
                  "directory")),
          new ToolboxToolView(
              TERRAIN_MOSAIC,
              "地形镶嵌",
              "terrain",
              "地形数据处理",
              "terrain",
              "将多幅高程 DEM 数据拼接合并为连续完整的地形栅格文件。",
              List.of("workspace"),
              List.of("tif", "tiff", "img", "dem", "hgt"),
              true,
              orderedMap("resampling", "bilinear", "nodata", -9999.0)),
          new ToolboxToolView(
              DEM_CONTOUR,
              "DEM 等高线提取",
              "terrain",
              "地形数据处理",
              "vector",
              "按指定等高距从高程 DEM 提取等高线矢量，便于地形展示与分析。",
              List.of("workspace", "dataset"),
              List.of("tif", "tiff", "img", "dem", "hgt"),
              false,
              orderedMap(
                  "interval", 50.0,
                  "elevationField", "elevation",
                  "outputFormat", "gpkg")),
          // 3. 矢量数据处理
          new ToolboxToolView(
              VECTOR_TILES,
              "矢量切片（MVT）",
              "vector",
              "矢量数据处理",
              "vector",
              "将矢量数据生成轻量化 MVT 切片（散列 PBF、MBTiles 或 ZIP 包），适合大批量要素流畅加载。",
              List.of("workspace", "dataset"),
              List.of("shp", "zip", "geojson", "json", "gpkg"),
              false,
              orderedMap(
                  "minZoom", 0, "maxZoom", 14, "outputPackage", "mbtiles", "simplify", true)),
          new ToolboxToolView(
              VECTOR_SIMPLIFY,
              "矢量抽稀简化",
              "vector",
              "矢量数据处理",
              "vector",
              "按容差对矢量几何进行抽稀简化，减少节点数并保持基本拓扑形态。",
              List.of("workspace", "dataset"),
              List.of("shp", "zip", "geojson", "json", "gpkg"),
              false,
              orderedMap("tolerance", 0.0001, "preserveTopology", true, "outputFormat", "gpkg")),
          // 4. 三维数据与模型切片
          new ToolboxToolView(
              WHITE_MODEL_3DTILES,
              "建筑白模切片",
              "tiles3d",
              "三维数据与模型切片",
              "tiles3d",
              "将矢量建筑轮廓面按高度或层数字段拉伸生成 3D Tiles 白模，支持属性保留、外墙配色与层级细节。",
              List.of("workspace", "dataset"),
              List.of("shp", "zip", "geojson", "json", "gpkg"),
              false,
              orderedMap(
                  "heightField",
                  "height",
                  "baseHeightField",
                  "",
                  "heightScale",
                  1.0,
                  "defaultHeight",
                  10.0,
                  "color",
                  "#E2E8F0",
                  "textureMode",
                  "none",
                  "lodLevels",
                  2,
                  "keepAttributes",
                  true,
                  "draco",
                  false)),
          new ToolboxToolView(
              MODEL_TO_3DTILES,
              "三维模型转 3D Tiles",
              "tiles3d",
              "三维数据与模型切片",
              "tiles3d",
              "将 OBJ / FBX / GLB / glTF / STL / PLY 等通用模型转换为 3D Tiles，支持定位、旋转缩放与几何纹理压缩。",
              List.of("workspace", "dataset"),
              List.of("obj", "fbx", "glb", "gltf", "stl", "ply", "zip"),
              false,
              orderedMap(
                  "lng", 116.397,
                  "lat", 39.908,
                  "alt", 0.0,
                  "heading", 0.0,
                  "pitch", 0.0,
                  "roll", 0.0,
                  "scale", 1.0,
                  "upAxis", "Y",
                  "draco", false,
                  "textureFormat", "original",
                  "simplifyRatio", 1.0)),
          new ToolboxToolView(
              MODEL_CONVERT,
              "三维模型格式转换",
              "tiles3d",
              "三维数据与模型切片",
              "tiles3d",
              "在 OBJ / FBX / GLB / glTF 等三维模型格式之间互转，支持调整向上轴、缩放与几何压缩。",
              List.of("workspace", "dataset"),
              List.of("obj", "fbx", "glb", "gltf", "stl", "ply", "zip"),
              false,
              orderedMap("targetFormat", "glb", "upAxis", "Y", "draco", false, "scale", 1.0)),
          new ToolboxToolView(
              POINTCLOUD_3DTILES,
              "点云切片",
              "tiles3d",
              "三维数据与模型切片",
              "tiles3d",
              "将 LAS / LAZ / PLY 点云数据切分为 3D Tiles，支持按颜色、高程或反射强度着色。",
              List.of("workspace"),
              List.of("las", "laz", "ply"),
              false,
              orderedMap(
                  "maxPointsPerTile",
                  60000,
                  "colorMode",
                  "rgb",
                  "geometricErrorScale",
                  1.0,
                  "draco",
                  false)),
          new ToolboxToolView(
              OSGB_3DTILES,
              "倾斜摄影转 3D Tiles",
              "tiles3d",
              "三维数据与模型切片",
              "tiles3d",
              "将倾斜摄影 OSGB 目录转换为 3D Tiles，支持坐标定位、顶层重建与纹理压缩。",
              List.of("workspace"),
              List.of("osgb", "xml", "zip"),
              false,
              orderedMap(
                  "draco",
                  false,
                  "textureFormat",
                  "webp",
                  "rebuildTopLod",
                  true,
                  "maxConcurrency",
                  4)),
          // 5. 瓦片与模型后处理
          new ToolboxToolView(
              TILES3D_TRANSFORM,
              "3D Tiles 空间纠偏",
              "postprocess",
              "瓦片与模型后处理",
              "postprocess",
              "对已有 3D Tiles 目录调整经纬度、高程、偏航俯仰角或缩放比例，修正模型落位偏差。",
              List.of("workspace", "dataset"),
              List.of("json"),
              false,
              orderedMap(
                  "mode", "offset",
                  "offsetX", 0.0,
                  "offsetY", 0.0,
                  "offsetZ", 0.0,
                  "heading", 0.0,
                  "pitch", 0.0,
                  "roll", 0.0,
                  "scale", 1.0)),
          new ToolboxToolView(
              TILES3D_MERGE,
              "3D Tiles 合并",
              "postprocess",
              "瓦片与模型后处理",
              "postprocess",
              "将多个 3D Tiles 数据合并为统一的入口索引，方便一次性加载浏览。",
              List.of("workspace"),
              List.of("json"),
              true,
              orderedMap("geometricError", 16.0)),
          new ToolboxToolView(
              TILES3D_COMPRESS,
              "3D Tiles 压缩优化",
              "postprocess",
              "瓦片与模型后处理",
              "postprocess",
              "对已有 3D Tiles 进行几何与纹理压缩以减小体积，可选升级至 1.1 标准。",
              List.of("workspace", "dataset"),
              List.of("json"),
              false,
              orderedMap(
                  "draco", true,
                  "textureFormat", "webp",
                  "upgradeTo11", false)),
          // 6. 通用工具
          new ToolboxToolView(
              REPROJECT,
              "坐标系重投影",
              "common",
              "通用工具",
              "vector",
              "将矢量、影像或地形数据转换到目标坐标系（默认 CGCS2000 EPSG:4490）。",
              List.of("workspace", "dataset"),
              List.of("shp", "zip", "geojson", "json", "gpkg", "kml", "dxf", "tif", "tiff", "img"),
              false,
              orderedMap("targetSrid", 4490, "resampling", "bilinear")),
          new ToolboxToolView(
              FORMAT_CONVERT,
              "数据格式转换",
              "common",
              "通用工具",
              "vector",
              "在常用矢量格式或栅格格式之间进行无损格式互转，支持设置矢量字符编码。",
              List.of("workspace", "dataset"),
              List.of("shp", "zip", "geojson", "json", "gpkg", "kml", "dxf", "tif", "tiff", "img"),
              false,
              orderedMap(
                  "dataKind", "vector",
                  "targetFormat", "gpkg",
                  "encoding", "UTF-8")),
          new ToolboxToolView(
              TILES_PACKAGE,
              "瓦片打包与格式互转",
              "common",
              "通用工具",
              "postprocess",
              "在散列瓦片目录、MBTiles 与 ZIP 压缩包之间互转，支持 XYZ / TMS 规则切换与合并。",
              List.of("workspace"),
              List.of("mbtiles", "zip"),
              true,
              orderedMap(
                  "outputFormat", "mbtiles",
                  "tileScheme", "xyz",
                  "imageFormat", "keep")));

  private static final Map<String, ToolboxToolView> TOOL_INDEX = buildIndex();

  private ToolboxCatalog() {}

  /** 返回全部数据工坊工具定义列表。 */
  public static List<ToolboxToolView> listAll() {
    return TOOLS;
  }

  /** 按工具编码查找工具定义。 */
  public static Optional<ToolboxToolView> findByType(String toolType) {
    if (toolType == null || toolType.isBlank()) {
      return Optional.empty();
    }
    return Optional.ofNullable(TOOL_INDEX.get(toolType.trim()));
  }

  /** 判断任务类型是否为数据工坊任务（兼容已废弃的历史 toolbox_* 记录）。 */
  public static boolean isToolboxJobType(String jobType) {
    return jobType != null && jobType.startsWith("toolbox_");
  }

  /** 解析工具对应的中文名称，未命中时返回原编码。 */
  public static String resolveToolName(String toolType) {
    ToolboxToolView view = TOOL_INDEX.get(toolType);
    return view == null ? toolType : view.name();
  }

  private static Map<String, ToolboxToolView> buildIndex() {
    Map<String, ToolboxToolView> index = new LinkedHashMap<>();
    for (ToolboxToolView tool : TOOLS) {
      index.put(tool.toolType(), tool);
    }
    return index;
  }

  private static Map<String, Object> orderedMap(Object... kv) {
    Map<String, Object> map = new LinkedHashMap<>();
    for (int i = 0; i < kv.length; i += 2) {
      map.put(String.valueOf(kv[i]), kv[i + 1]);
    }
    return map;
  }
}
