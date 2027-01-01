package com.gis.console.service.gis.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisGeologyScheme;
import com.gis.console.entity.gis.GisGeologyTexture;
import com.gis.console.entity.gis.dto.GisGeologySchemeRule;
import com.gis.console.entity.gis.dto.GisGeologySchemeSaveRequest;
import com.gis.console.entity.gis.vo.GisGeologySchemeView;
import com.gis.console.entity.gis.vo.GisGeologyTextureView;
import com.gis.console.mapper.gis.GisGeologySchemeMapper;
import com.gis.console.mapper.gis.GisGeologyTextureMapper;
import com.gis.console.storage.ObjectStorageClient;
import com.gis.console.storage.StorageProperties;
import java.util.List;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockMultipartFile;
import tools.jackson.databind.ObjectMapper;

class GeologyStyleServiceTest {

  @BeforeAll
  static void initMybatisPlusCache() {
    MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
    TableInfoHelper.initTableInfo(assistant, GisGeologyScheme.class);
    TableInfoHelper.initTableInfo(assistant, GisGeologyTexture.class);
  }

  @Test
  void uploadsCustomTextureAndProtectsBuiltinRecords() throws Exception {
    GisGeologyTextureMapper textureMapper = mock(GisGeologyTextureMapper.class);
    ObjectStorageClient storageClient = mock(ObjectStorageClient.class);

    when(textureMapper.selectCount(any())).thenReturn(0L);
    when(textureMapper.insert(any(GisGeologyTexture.class)))
        .thenAnswer(inv -> {
          GisGeologyTexture tex = inv.getArgument(0);
          tex.setId(501L);
          return 1;
        });

    GisGeologyTexture builtin = new GisGeologyTexture();
    builtin.setId(1L);
    builtin.setTenantId(0L);
    builtin.setIsBuiltin(true);
    when(textureMapper.selectById(1L)).thenReturn(builtin);

    GisGeologyTextureServiceImpl service =
        new GisGeologyTextureServiceImpl(textureMapper, storageClient, new StorageProperties(), "");

    MockMultipartFile png =
        new MockMultipartFile("file", "sandstone.png", "image/png", new byte[] {1, 2, 3, 4});
    GisGeologyTextureView created =
        service.create("custom_sandstone", "自定义砂岩贴图", "sandstone", "color_texture", 2.0, null, png);

    assertThat(created.id()).isEqualTo(501L);
    assertThat(created.objectKey()).isEqualTo("geology-textures/0/501.png");
    assertThat(created.previewUrl()).isEqualTo("/styles/geology-textures/0/501.png");
    verify(storageClient)
        .putObject(
            eq("gis-styles"), eq("geology-textures/0/501.png"), any(), eq(4L), eq("image/png"));

    MockMultipartFile badExt =
        new MockMultipartFile("file", "evil.sh", "text/plain", new byte[] {1, 2});
    assertThatThrownBy(
            () -> service.create("bad_file", "非法文件", "fill", "pattern_mask", 1.0, null, badExt))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    assertThatThrownBy(() -> service.delete(1L))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.FORBIDDEN);
  }

  @Test
  void validatesSchemeRulesClonesBuiltinAndSwitchesDefault() {
    GisGeologySchemeMapper schemeMapper = mock(GisGeologySchemeMapper.class);
    GisGeologyTextureMapper textureMapper = mock(GisGeologyTextureMapper.class);

    GisGeologyTexture otherTenantTex = new GisGeologyTexture();
    otherTenantTex.setId(99L);
    otherTenantTex.setTenantId(9L);
    otherTenantTex.setIsBuiltin(false);
    when(textureMapper.selectById(99L)).thenReturn(otherTenantTex);

    GisGeologyTexture builtinTex = new GisGeologyTexture();
    builtinTex.setId(10L);
    builtinTex.setTenantId(0L);
    builtinTex.setIsBuiltin(true);
    when(textureMapper.selectById(10L)).thenReturn(builtinTex);

    GisGeologyScheme builtinScheme = new GisGeologyScheme();
    builtinScheme.setId(1L);
    builtinScheme.setTenantId(0L);
    builtinScheme.setName("标准地质纯色方案");
    builtinScheme.setIsBuiltin(true);
    builtinScheme.setIsDefault(true);
    builtinScheme.setRulesJson(
        "[{\"lithologyCode\":\"fill\",\"matchKeywords\":[\"填土\"],\"fillMode\":\"solid\",\"color\":\"#C8A97E\",\"uvScale\":1.0,\"opacity\":1.0,\"roughness\":0.85}]");
    when(schemeMapper.selectById(1L)).thenReturn(builtinScheme);

    when(schemeMapper.insert(any(GisGeologyScheme.class)))
        .thenAnswer(inv -> {
          GisGeologyScheme s = inv.getArgument(0);
          s.setId(2L);
          return 1;
        });

    GisGeologySchemeServiceImpl service =
        new GisGeologySchemeServiceImpl(schemeMapper, textureMapper, new ObjectMapper());

    // 内置禁止删除与修改
    assertThatThrownBy(() -> service.delete(1L))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.FORBIDDEN);

    // 跨租户贴图禁止引用
    assertThatThrownBy(() ->
            service.create(
                new GisGeologySchemeSaveRequest(
                    "越权方案",
                    null,
                    false,
                    List.of(
                        new GisGeologySchemeRule(
                            "Q4ml",
                            "fill",
                            List.of("填土"),
                            "tinted_texture",
                            "#C8A97E",
                            99L,
                            1.0,
                            1.0,
                            0.85)))))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.FORBIDDEN);

    // 非法颜色拒绝
    assertThatThrownBy(() ->
            service.create(
                new GisGeologySchemeSaveRequest(
                    "错误色值",
                    null,
                    false,
                    List.of(
                        new GisGeologySchemeRule(
                            "Q4ml",
                            "fill",
                            List.of(),
                            "solid",
                            "not-a-hex",
                            null,
                            1.0,
                            1.0,
                            0.85)))))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    // 复制派生内置方案
    GisGeologySchemeView cloned = service.cloneScheme(1L, "项目定制方案");
    assertThat(cloned.id()).isEqualTo(2L);
    assertThat(cloned.name()).isEqualTo("项目定制方案");
    assertThat(cloned.isBuiltin()).isFalse();
    assertThat(cloned.isDefault()).isFalse();
    assertThat(cloned.rules()).hasSize(1);

    // 合法创建并设为默认
    GisGeologySchemeView created =
        service.create(
            new GisGeologySchemeSaveRequest(
                "工程纹理方案",
                "desc",
                true,
                List.of(
                    new GisGeologySchemeRule(
                        null,
                        "sandstone",
                        List.of("砂岩"),
                        "tinted_texture",
                        "#c68d55",
                        10L,
                        1.5,
                        0.9,
                        0.8))));
    assertThat(created.isDefault()).isTrue();
    verify(schemeMapper).update(any(), any());
  }
}
