package com.gis.console.service.gis.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisStyleTemplate;
import com.gis.console.entity.gis.dto.GisStyleConfig;
import com.gis.console.entity.gis.dto.GisStyleTemplateSaveRequest;
import com.gis.console.mapper.gis.GisStyleTemplateMapper;
import java.util.List;
import org.junit.jupiter.api.Test;
import tools.jackson.databind.ObjectMapper;

class GisStyleTemplateServiceImplTest {

  @Test
  void managesCustomTemplatesAndProtectsBuiltinTemplates() {
    GisStyleTemplateMapper mapper = mock(GisStyleTemplateMapper.class);
    GisStyleTemplateServiceImpl service =
        new GisStyleTemplateServiceImpl(
            mapper, new MapnikStyleBuilder("gis-cog"), new ObjectMapper());

    GisStyleTemplate builtin = new GisStyleTemplate();
    builtin.setId(1L);
    builtin.setTenantId(0L);
    builtin.setName("政务浅蓝行政区");
    builtin.setCategory("vector");
    builtin.setGeometryType("polygon");
    builtin.setStyleJson("{}");
    builtin.setIsBuiltin(true);

    GisStyleTemplate custom = new GisStyleTemplate();
    custom.setId(2L);
    custom.setTenantId(0L);
    custom.setName("自定义样式");
    custom.setCategory("vector");
    custom.setGeometryType("polygon");
    custom.setStyleJson("{}");
    custom.setIsBuiltin(false);

    when(mapper.selectList(any())).thenReturn(List.of(builtin, custom));
    when(mapper.selectById(1L)).thenReturn(builtin);
    when(mapper.selectById(2L)).thenReturn(custom);
    when(mapper.insert(any(GisStyleTemplate.class)))
        .thenAnswer(inv -> {
          GisStyleTemplate t = inv.getArgument(0);
          t.setId(10L);
          return 1;
        });

    assertThat(service.list("vector", "polygon")).hasSize(2);

    GisStyleConfig validStyle = new GisStyleConfig("#3B82F6", 0.5, "#1D4ED8", 1.2, null, null);
    var created =
        service.create(
            new GisStyleTemplateSaveRequest("新模板", "测试", "vector", "polygon", validStyle));
    assertThat(created.id()).isEqualTo(10L);
    assertThat(created.isBuiltin()).isFalse();

    assertThatThrownBy(() ->
            service.update(
                1L, new GisStyleTemplateSaveRequest("改内置", null, "vector", "polygon", validStyle)))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.FORBIDDEN);

    assertThatThrownBy(() -> service.delete(1L))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.FORBIDDEN);

    service.update(
        2L, new GisStyleTemplateSaveRequest("已更新", "desc", "vector", "polygon", validStyle));
    verify(mapper).updateById(custom);

    service.delete(2L);
    verify(mapper).deleteById(2L);
  }
}
