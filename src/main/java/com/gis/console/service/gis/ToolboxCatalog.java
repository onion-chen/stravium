package com.gis.console.service.gis;

import com.gis.console.entity.gis.vo.ToolboxToolView;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/** 数据处理工具箱标准工具目录（统一维护 11 类开源处理工具的元数据与默认参数）。 */
public final class ToolboxCatalog {

  public static final String WHITE_MODEL_3DTILES = "toolbox_white_model_3dtiles";
  public static final String MODEL_TO_3DTILES = "toolbox_model_to_3dtiles";
  public static final String POINTCLOUD_3DTILES = "toolbox_pointcloud_3dtiles";
  public static final String OSGB_3DTILES = "toolbox_osgb_3dtiles";
  public static final String TILES3D_TRANSFORM = "toolbox_3dtiles_transform";
  public static final String TILES3D_PROCESS = "toolbox_3dtiles_process";
  public static final String TILES_PACKAGE = "toolbox_tiles_package";
  public static final String IMAGERY_PROCESS = "toolbox_imagery_process";
  public static final String TERRAIN_TILES = "toolbox_terrain_tiles";
  public static final String VECTOR_TILES = "toolbox_vector_tiles";
  public static final String FORMAT_REPROJECT = "toolbox_format_reproject";

  private static final List<ToolboxToolView> TOOLS =
      List.of(
          new ToolboxToolView(
              WHITE_MODEL_3DTILES,
              "建筑白模切片",
              "tiles3d",
              "三维数据切片",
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
              "通用三维模型转 3D Tiles",
              "tiles3d",
              "三维数据切片",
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
              POINTCLOUD_3DTILES,
              "点云切片",
              "tiles3d",
              "三维数据切片",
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
              "倾斜摄影（OSGB）转 3D Tiles",
              "tiles3d",
              "三维数据切片",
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
              TILES3D_PROCESS,
              "3D Tiles 合并与压缩",
              "postprocess",
              "瓦片与模型后处理",
              "postprocess",
              "支持多个 3D Tiles 合并为一个入口、二次几何与纹理压缩，或升级至 1.1 版本。",
              List.of("workspace"),
              List.of("json"),
              true,
              orderedMap(
                  "action", "compress",
                  "draco", true,
                  "textureFormat", "webp")),
          new ToolboxToolView(
              TILES_PACKAGE,
              "瓦片格式互转与打包",
              "postprocess",
              "瓦片与模型后处理",
              "postprocess",
              "在散列瓦片目录、MBTiles 与 ZIP 压缩包之间互转，支持 XYZ / TMS 规则切换与合并。",
              List.of("workspace"),
              List.of("mbtiles", "zip"),
              true,
              orderedMap(
                  "outputFormat", "mbtiles",
                  "tileScheme", "xyz",
                  "imageFormat", "keep")),
          new ToolboxToolView(
              IMAGERY_PROCESS,
              "影像镶嵌、裁剪与切片",
              "processing",
              "影像、地形与矢量加工",
              "imagery",
              "支持多幅影像镶嵌、按范围裁剪、去除黑边并输出指定级别与格式的瓦片或 GeoTIFF。",
              List.of("workspace", "dataset"),
              List.of("tif", "tiff", "img", "jp2", "vrt"),
              true,
              orderedMap(
                  "operation", "tile",
                  "minZoom", 0,
                  "maxZoom", 16,
                  "format", "png",
                  "outputPackage", "directory",
                  "resampling", "bilinear")),
          new ToolboxToolView(
              TERRAIN_TILES,
              "地形镶嵌与切片",
              "processing",
              "影像、地形与矢量加工",
              "terrain",
              "将单幅或多幅高程 DEM 镶嵌并切分为 Quantized-Mesh 或 Terrain-RGB 地形瓦片。",
              List.of("workspace", "dataset"),
              List.of("tif", "tiff", "img", "dem", "hgt"),
              true,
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
              VECTOR_TILES,
              "矢量切片（MVT）",
              "processing",
              "影像、地形与矢量加工",
              "vector",
              "将矢量数据生成轻量化 MVT 切片（散列 PBF、MBTiles 或 ZIP 包），适合大批量要素流畅加载。",
              List.of("workspace", "dataset"),
              List.of("shp", "zip", "geojson", "json", "gpkg"),
              false,
              orderedMap(
                  "minZoom", 0, "maxZoom", 14, "outputPackage", "mbtiles", "simplify", true)),
          new ToolboxToolView(
              FORMAT_REPROJECT,
              "格式转换与坐标系重投影",
              "processing",
              "影像、地形与矢量加工",
              "vector",
              "支持常用矢量与栅格格式互转及坐标系批量重投影（默认目标 CGCS2000 EPSG:4490）。",
              List.of("workspace", "dataset"),
              List.of("shp", "zip", "geojson", "json", "gpkg", "kml", "dxf", "tif", "tiff", "img"),
              true,
              orderedMap(
                  "dataKind", "vector",
                  "targetFormat", "gpkg",
                  "targetSrid", 4490,
                  "encoding", "UTF-8")));

  private static final Map<String, ToolboxToolView> TOOL_INDEX = buildIndex();

  private ToolboxCatalog() {}

  /** 返回全部工具箱工具定义列表。 */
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

  /** 判断任务类型是否为工具箱任务。 */
  public static boolean isToolboxJobType(String jobType) {
    return jobType != null && TOOL_INDEX.containsKey(jobType);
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
