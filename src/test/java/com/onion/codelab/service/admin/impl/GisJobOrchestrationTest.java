package com.onion.codelab.service.admin.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.common.TraceId;
import com.onion.codelab.entity.admin.GisDataset;
import com.onion.codelab.entity.admin.GisJob;
import com.onion.codelab.entity.admin.GisOutbox;
import com.onion.codelab.entity.admin.dto.GisJobCreateRequest;
import com.onion.codelab.entity.admin.vo.GisJobView;
import com.onion.codelab.mapper.admin.GisDatasetMapper;
import com.onion.codelab.mapper.admin.GisJobMapper;
import com.onion.codelab.mapper.admin.GisOutboxMapper;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.slf4j.MDC;
import tools.jackson.databind.ObjectMapper;

class GisJobOrchestrationTest {

  @AfterEach
  void clearMdc() {
    MDC.clear();
  }

  @Test
  void routesProbeToLightAndBuildCogToHeavyWithOutboxAndTraceId() {
    GisJobMapper jobMapper = mock(GisJobMapper.class);
    GisOutboxMapper outboxMapper = mock(GisOutboxMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);

    GisDataset dataset = new GisDataset();
    dataset.setId(88L);
    dataset.setTenantId(0L);
    when(datasetMapper.selectById(88L)).thenReturn(dataset);
    when(jobMapper.insert(any(GisJob.class)))
        .thenAnswer(inv -> {
          GisJob job = inv.getArgument(0);
          job.setId(1024L);
          return 1;
        });

    MDC.put(TraceId.MDC_KEY, "trace-xyz-123");
    GisJobAdminServiceImpl service =
        new GisJobAdminServiceImpl(jobMapper, outboxMapper, datasetMapper, new ObjectMapper());

    GisJobView heavy =
        service.submit(new GisJobCreateRequest(88L, "build_cog", Map.of("compress", "deflate")));
    assertThat(heavy.queue()).isEqualTo("heavy");
    assertThat(heavy.traceId()).isEqualTo("trace-xyz-123");

    ArgumentCaptor<GisOutbox> outboxCaptor = ArgumentCaptor.forClass(GisOutbox.class);
    verify(outboxMapper).insert(outboxCaptor.capture());
    GisOutbox outbox = outboxCaptor.getValue();
    assertThat(outbox.getQueueName()).isEqualTo("gis.jobs.heavy");
    assertThat(outbox.getTraceId()).isEqualTo("trace-xyz-123");
    assertThat(outbox.getPayloadJson())
        .contains("\"jobId\":1024")
        .contains("\"datasetId\":88")
        .contains("\"jobType\":\"build_cog\"")
        .contains("\"traceId\":\"trace-xyz-123\"");

    assertThat(GisJobAdminServiceImpl.routeQueue("probe")).isEqualTo("light");
    assertThat(GisJobAdminServiceImpl.toMqQueueName("light")).isEqualTo("gis.jobs.light");
  }

  @Test
  void rejectsUnsupportedJobType() {
    GisJobAdminServiceImpl service =
        new GisJobAdminServiceImpl(
            mock(GisJobMapper.class),
            mock(GisOutboxMapper.class),
            mock(GisDatasetMapper.class),
            new ObjectMapper());
    assertThatThrownBy(() -> service.submit(new GisJobCreateRequest(1L, "exec_shell", Map.of())))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }
}
