package com.gis.console.service.gis;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.gis.console.common.BizException;
import com.gis.console.config.ToolboxProperties;
import com.gis.console.entity.gis.GisToolboxSetting;
import com.gis.console.entity.gis.dto.ToolboxSettingUpdateRequest;
import com.gis.console.entity.gis.vo.ToolboxBrowseView;
import com.gis.console.entity.gis.vo.ToolboxFileEntryView;
import com.gis.console.entity.gis.vo.ToolboxSettingView;
import com.gis.console.mapper.gis.GisToolboxSettingMapper;
import com.gis.console.service.gis.impl.ToolboxWorkspaceServiceImpl;
import java.nio.file.Files;
import java.nio.file.Path;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/** {@link ToolboxWorkspaceServiceImpl} 单元测试。 */
class ToolboxWorkspaceServiceImplTest {

  @TempDir Path tempDir;

  private GisToolboxSettingMapper settingMapper;
  private ToolboxProperties properties;
  private ToolboxWorkspaceServiceImpl service;

  @BeforeEach
  void setUp() {
    settingMapper = mock(GisToolboxSettingMapper.class);
    properties = new ToolboxProperties();
    properties.setDefaultDataDir(tempDir.resolve("workspace").toString());
    service = new ToolboxWorkspaceServiceImpl(settingMapper, properties);
  }

  @Test
  void shouldCreateStandardDirectoriesWhenUpdatingSettings() {
    Path customDir = tempDir.resolve("custom-ws");
    when(settingMapper.selectOne(any())).thenReturn(null);
    when(settingMapper.insert(any(GisToolboxSetting.class))).thenReturn(1);

    ToolboxSettingView view =
        service.updateSettings(new ToolboxSettingUpdateRequest(customDir.toString(), true));

    assertThat(view.exists()).isTrue();
    assertThat(view.writable()).isTrue();
    assertThat(Files.isDirectory(customDir.resolve("inputs"))).isTrue();
    assertThat(Files.isDirectory(customDir.resolve("outputs/tiles3d"))).isTrue();
    assertThat(Files.isDirectory(customDir.resolve("outputs/postprocess"))).isTrue();
    assertThat(Files.isDirectory(customDir.resolve("outputs/imagery"))).isTrue();
    assertThat(Files.isDirectory(customDir.resolve("outputs/terrain"))).isTrue();
    assertThat(Files.isDirectory(customDir.resolve("outputs/vector"))).isTrue();
    assertThat(Files.isDirectory(customDir.resolve(".tmp"))).isTrue();
  }

  @Test
  void shouldRejectDataDirOutsideAllowedRoots() {
    Path allowed = tempDir.resolve("allowed");
    Path outside = tempDir.resolve("outside");
    properties.setAllowedRoots(allowed.toString());

    assertThatThrownBy(
            () -> service.updateSettings(new ToolboxSettingUpdateRequest(outside.toString(), true)))
        .isInstanceOf(BizException.class)
        .hasMessageContaining("允许的根目录");
  }

  @Test
  void shouldRejectPathTraversalInBrowseAndMkdir() {
    when(settingMapper.selectOne(any())).thenReturn(null);

    assertThatThrownBy(() -> service.browse("../secret", false))
        .isInstanceOf(BizException.class)
        .hasMessageContaining("..");

    assertThatThrownBy(() -> service.mkdir("inputs/../../escape"))
        .isInstanceOf(BizException.class)
        .hasMessageContaining("..");
  }

  @Test
  void shouldBrowseAndCreateSubdirectoryInsideWorkspace() throws Exception {
    when(settingMapper.selectOne(any())).thenReturn(null);

    ToolboxFileEntryView created = service.mkdir("inputs/buildings");
    assertThat(created.directory()).isTrue();
    assertThat(created.relativePath()).isEqualTo("inputs/buildings");

    Path sample = service.currentDataDir().resolve("inputs/buildings/city.geojson");
    Files.writeString(sample, "{}");

    ToolboxBrowseView browse = service.browse("inputs/buildings", false);
    assertThat(browse.entries()).hasSize(1);
    assertThat(browse.entries().get(0).name()).isEqualTo("city.geojson");
    assertThat(browse.entries().get(0).extension()).isEqualTo("geojson");

    Path resolvedInput =
        service.resolveAndValidateInput(service.currentDataDir(), "inputs/buildings/city.geojson");
    assertThat(Files.exists(resolvedInput)).isTrue();
  }

  @Test
  void shouldAllocateOutputDirUnderCategory() {
    Path dataDir = service.currentDataDir();
    String rel = service.allocateOutputDir(dataDir, "tiles3d", "北京白模 生成!", 42L, null);
    assertThat(rel).startsWith("outputs/tiles3d/").endsWith("_42");
    assertThat(Files.isDirectory(dataDir.resolve(rel))).isTrue();

    String customRel = service.allocateOutputDir(dataDir, "vector", "mvt", 99L, "city_mvt_v1");
    assertThat(customRel).isEqualTo("outputs/vector/city_mvt_v1");
    assertThat(Files.isDirectory(dataDir.resolve(customRel))).isTrue();
  }
}
