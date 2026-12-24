package com.gis.console.service.gis.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.vo.GeologyValidateView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.service.gis.GeologyBoreholeService.TemplateFile;
import com.gis.console.storage.ObjectStorageClient;
import com.gis.console.storage.StorageProperties;
import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockMultipartFile;

class GeologyBoreholeServiceTest {

  private GeologyBoreholeServiceImpl createService(
      GisDatasetMapper datasetMapper, ObjectStorageClient storageClient) {
    return new GeologyBoreholeServiceImpl(datasetMapper, storageClient, new StorageProperties());
  }

  @Test
  void templatesRoundTripValidationForZipXlsxAndCsv() {
    GeologyBoreholeServiceImpl service =
        createService(mock(GisDatasetMapper.class), mock(ObjectStorageClient.class));

    for (String format : new String[] {"zip", "xlsx", "csv"}) {
      TemplateFile tpl = service.generateTemplate(format);
      assertThat(tpl.content()).isNotEmpty();

      MockMultipartFile upload =
          new MockMultipartFile("file", tpl.filename(), tpl.contentType(), tpl.content());
      GeologyValidateView view = service.validateUpload(upload, null, 4326);

      assertThat(view.valid()).as("format %s", format).isTrue();
      assertThat(view.sourceFormat()).isEqualTo(format);
      assertThat(view.boreholeCount()).isEqualTo(4);
      assertThat(view.strataRowCount()).isEqualTo(16);
      assertThat(view.stratumCount()).isEqualTo(4);
      assertThat(view.errors()).isEmpty();
      assertThat(view.warnings()).isEmpty();
      assertThat(view.crsName()).contains("EPSG:4326");
      assertThat(view.strataSummary())
          .extracting(s -> s.stratumCode())
          .containsExactly("Q4ml", "Q3al", "N2", "K1");
    }
  }

  @Test
  void detectsOverlapExceedingDepthCoreGapAndForeignKeyMissing() {
    GeologyBoreholeServiceImpl service =
        createService(mock(GisDatasetMapper.class), mock(ObjectStorageClient.class));

    String csv =
        """
        hole_id,x,y,elevation,total_depth,layer_seq,stratum_code,stratum_name,lithology_code,top_depth,bottom_depth
        ZK01,114.30,30.58,20,20,1,Q4ml,素填土,fill,0,5
        ZK01,114.30,30.58,20,20,2,Q3al,粉质粘土,silty_clay,4,10
        ZK01,114.30,30.58,20,20,3,N2,泥岩,mudstone,12,25
        ZK02,114.31,30.58,20,20,1,Q4ml,素填土,fill,0,5
        ZK03,114.30,30.59,20,20,1,Q4ml,素填土,fill,0,5
        """;
    MockMultipartFile file =
        new MockMultipartFile("file", "bad.csv", "text/csv", csv.getBytes(StandardCharsets.UTF_8));

    GeologyValidateView result = service.validateUpload(file, null, 4547);
    assertThat(result.valid()).isFalse();
    assertThat(result.errors())
        .extracting(e -> e.code())
        .contains("DEPTH_OVERLAP", "EXCEEDS_TOTAL_DEPTH");
    assertThat(result.warnings()).extracting(w -> w.code()).contains("CORE_GAP");
  }

  @Test
  void detectsInsufficientAndCollinearBoreholes() {
    GeologyBoreholeServiceImpl service =
        createService(mock(GisDatasetMapper.class), mock(ObjectStorageClient.class));

    String twoHoles =
        """
        hole_id,x,y,elevation,total_depth,layer_seq,stratum_code,stratum_name,lithology_code,top_depth,bottom_depth
        ZK01,114.30,30.58,20,20,1,Q4ml,素填土,fill,0,5
        ZK02,114.31,30.58,20,20,1,Q4ml,素填土,fill,0,5
        """;
    GeologyValidateView twoView =
        service.validateUpload(
            new MockMultipartFile(
                "file", "two.csv", "text/csv", twoHoles.getBytes(StandardCharsets.UTF_8)),
            null,
            4326);
    assertThat(twoView.valid()).isFalse();
    assertThat(twoView.errors()).extracting(e -> e.code()).contains("INSUFFICIENT_BOREHOLES");

    String collinear =
        """
        hole_id,x,y,elevation,total_depth,layer_seq,stratum_code,stratum_name,lithology_code,top_depth,bottom_depth
        ZK01,114.30,30.58,20,20,1,Q4ml,素填土,fill,0,5
        ZK02,114.31,30.58,20,20,1,Q4ml,素填土,fill,0,5
        ZK03,114.32,30.58,20,20,1,Q4ml,素填土,fill,0,5
        """;
    GeologyValidateView colView =
        service.validateUpload(
            new MockMultipartFile(
                "file", "col.csv", "text/csv", collinear.getBytes(StandardCharsets.UTF_8)),
            null,
            4326);
    assertThat(colView.valid()).isFalse();
    assertThat(colView.errors()).extracting(e -> e.code()).contains("COLLINEAR_BOREHOLES");
  }

  @Test
  void rejectsMissingOrInvalidSridAndValidatesByDatasetId() throws Exception {
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    ObjectStorageClient storageClient = mock(ObjectStorageClient.class);
    GeologyBoreholeServiceImpl service = createService(datasetMapper, storageClient);

    assertThatThrownBy(() -> service.validateDataset(1L, null))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    byte[] csvBytes = service.generateTemplate("csv").content();
    GisDataset dataset = new GisDataset();
    dataset.setId(77L);
    dataset.setCategory("geology");
    dataset.setRawKey("raw/geology/boreholes.csv");
    when(datasetMapper.selectById(77L)).thenReturn(dataset);
    when(storageClient.getObject("gis-raw", "raw/geology/boreholes.csv"))
        .thenReturn(new ByteArrayInputStream(csvBytes));

    GeologyValidateView view = service.validateDataset(77L, 4490);
    assertThat(view.valid()).isTrue();
    assertThat(view.boreholeCount()).isEqualTo(4);
  }
}
