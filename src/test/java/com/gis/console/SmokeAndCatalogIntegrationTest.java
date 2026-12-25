package com.gis.console;

import static org.assertj.core.api.Assertions.assertThat;

import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.dto.GisJobCreateRequest;
import com.gis.console.entity.gis.dto.GisLayerSaveRequest;
import com.gis.console.entity.gis.dto.GisStyleConfig;
import com.gis.console.entity.gis.vo.GisJobView;
import com.gis.console.entity.gis.vo.GisLayerAdminView;
import com.gis.console.entity.gis.vo.GisLayerPreviewView;
import com.gis.console.entity.gis.vo.GisLayerPublicView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.mapper.gis.SystemMapper;
import com.gis.console.service.gis.GisJobService;
import com.gis.console.service.gis.GisLayerService;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.transaction.annotation.Transactional;

/** 冒烟与核心目录集成测试（连接真实 PostgreSQL 18 + PostGIS 3.7，自动执行 Flyway V1 迁移）。 */
@SpringBootTest
@Transactional
class SmokeAndCatalogIntegrationTest {

  @Autowired private SystemMapper systemMapper;
  @Autowired private GisDatasetMapper datasetMapper;
  @Autowired private GisLayerService layerService;
  @Autowired private GisJobService jobService;

  @Test
  void postgisIsReachableAndSupportsAllFourAssetCategories() {
    assertThat(systemMapper.postgisVersion()).startsWith("3.");
    String suffix = UUID.randomUUID().toString().replace("-", "").substring(0, 8);

    GisDataset vector = insertReadyDataset("vec-" + suffix, "vector", "raw/v.zip", null);
    vector.setTableName("gis_data.layer_" + vector.getId());
    vector.setSrid(4326);
    vector.setBbox(new Double[] {116.1, 39.8, 116.6, 40.1});
    datasetMapper.updateById(vector);

    GisDataset loadedVector = datasetMapper.selectById(vector.getId());
    assertThat(loadedVector.getBbox()).containsExactly(116.1, 39.8, 116.6, 40.1);

    GisDataset imagery = insertReadyDataset("img-" + suffix, "imagery", "raw/i.tif", "cog/1.tif");
    GisDataset terrain = insertReadyDataset("dem-" + suffix, "terrain", "raw/dem.tif", "terrain/1");
    GisDataset model3d =
        insertReadyDataset("m3d-" + suffix, "model_3d", "raw/m.zip", "models/1/tileset.json");
    model3d.setCenterLng(120.15);
    model3d.setCenterLat(30.27);
    model3d.setCenterAlt(42.5);
    datasetMapper.updateById(model3d);

    GisLayerAdminView vecLayer =
        layerService.create(
            new GisLayerSaveRequest(
                vector.getId(),
                "vec-" + suffix,
                "矢量测试层",
                "wms_wmts",
                "1.3.0",
                "public",
                0,
                18,
                true,
                new GisStyleConfig("#3B82F6", 0.5, "#1D4ED8", 1.5, null, null)));
    GisLayerAdminView terLayer =
        layerService.create(
            new GisLayerSaveRequest(
                terrain.getId(),
                "dem-" + suffix,
                "地形测试层",
                "terrain",
                null,
                "public",
                0,
                16,
                true,
                null));
    GisLayerAdminView m3dLayer =
        layerService.create(
            new GisLayerSaveRequest(
                model3d.getId(),
                "m3d-" + suffix,
                "三维模型层",
                "3dtiles",
                "1.0",
                "public",
                0,
                20,
                true,
                null));
    GisLayerAdminView privateLayer =
        layerService.create(
            new GisLayerSaveRequest(
                imagery.getId(),
                "priv-img-" + suffix,
                "私有影像层",
                "wms_wmts",
                "1.3.0",
                "private",
                0,
                18,
                true,
                new GisStyleConfig("#0EA5E9", 0.8, "#0369A1", 1.0, null, null)));

    assertThat(vecLayer.styleKey()).isNotBlank();
    assertThat(vecLayer.serviceVersion()).isEqualTo("1.3.0");
    assertThat(terLayer.serviceType()).isEqualTo("terrain");
    assertThat(terLayer.serviceVersion()).isEqualTo("1.0.0");
    assertThat(m3dLayer.serviceType()).isEqualTo("3dtiles");
    assertThat(m3dLayer.serviceVersion()).isEqualTo("1.0");
    assertThat(privateLayer.visibility()).isEqualTo("private");

    List<GisLayerPublicView> publicLayers = layerService.listPublicLayers();
    assertThat(publicLayers)
        .anyMatch(l -> l.slug().equals("vec-" + suffix) && l.serviceUrl().contains("/tiles/"))
        .anyMatch(l -> l.slug().equals("dem-" + suffix) && l.serviceUrl().contains("/terrain/"))
        .anyMatch(l ->
            l.slug().equals("m3d-" + suffix)
                && l.serviceUrl().contains("/3dtiles/")
                && Double.valueOf(120.15).equals(l.centerLng()))
        .noneMatch(l -> l.slug().equals("priv-img-" + suffix));

    List<GisLayerPreviewView> previewLayers =
        layerService.listPreviewLayers(null, null, null, true);
    assertThat(previewLayers)
        .anyMatch(l -> l.slug().equals("vec-" + suffix) && "public".equals(l.visibility()))
        .anyMatch(l ->
            l.slug().equals("priv-img-" + suffix)
                && "private".equals(l.visibility())
                && l.styleJson() != null);

    GisJobView job =
        jobService.submit(
            new GisJobCreateRequest(imagery.getId(), "build_cog", Map.of("compress", "deflate")));
    assertThat(job.id()).isNotNull();
    assertThat(job.queue()).isEqualTo("heavy");
    assertThat(job.status()).isEqualTo("pending");
  }

  private GisDataset insertReadyDataset(
      String name, String category, String rawKey, String artifactKey) {
    GisDataset dataset = new GisDataset();
    dataset.setTenantId(0L);
    dataset.setName(name);
    dataset.setCategory(category);
    dataset.setRawKey(rawKey);
    dataset.setArtifactKey(artifactKey);
    dataset.setMetaJson("{}");
    dataset.setStatus("ready");
    datasetMapper.insert(dataset);
    return dataset;
  }
}
