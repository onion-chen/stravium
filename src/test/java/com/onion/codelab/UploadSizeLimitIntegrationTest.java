package com.onion.codelab;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.multipart;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.onion.codelab.common.TraceIdFilter;
import com.onion.codelab.security.JwtService;
import jakarta.servlet.Filter;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.context.WebApplicationContext;

/**
 * 上传超大文件用例：通过 properties 把上限压到 1KB，避免构造 5MB 请求体拖慢测试。
 *
 * <p>生产配置仍为 5MB（app.upload.max-size 默认值）。
 */
@SpringBootTest(properties = "app.upload.max-size=1KB")
@Transactional
@Import(TraceIdFilter.class)
class UploadSizeLimitIntegrationTest {

  @Autowired private WebApplicationContext webApplicationContext;
  @Autowired private JwtService jwtService;

  @Autowired
  @Qualifier("springSecurityFilterChain")
  private Filter springSecurityFilterChain;

  @Test
  void oversizedImageIsRejectedWithPayloadTooLarge() throws Exception {
    MockMvc mockMvc =
        MockMvcBuilders.webAppContextSetup(webApplicationContext)
            .addFilters(new TraceIdFilter(), springSecurityFilterChain)
            .build();
    // 2KB 已超过注入的 1KB 上限
    byte[] bytes = new byte[2048];
    MockMultipartFile oversized = new MockMultipartFile("file", "big.png", "image/png", bytes);

    mockMvc
        .perform(
            multipart("/api/v1/admin/upload")
                .file(oversized)
                .header("Authorization", "Bearer " + jwtService.issueToken("size-tester")))
        .andExpect(status().isPayloadTooLarge())
        .andExpect(jsonPath("$.code").value(41301));
  }
}
