package com.onion.codelab.service.admin.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.entity.admin.vo.UploadResult;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Base64;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.util.unit.DataSize;

class UploadServiceImplTest {

  private static final byte[] PNG_BYTES =
      Base64.getDecoder()
          .decode(
              "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==");

  private static final byte[] MIN_WEBP_BYTES =
      new byte[] {
        'R', 'I', 'F', 'F', 0x04, 0x00, 0x00, 0x00, 'W', 'E', 'B', 'P', 'V', 'P', '8', ' '
      };

  @TempDir Path tempDir;

  @Test
  void acceptsValidPngAndPersistsFile() throws Exception {
    UploadServiceImpl service = new UploadServiceImpl(tempDir.toString(), DataSize.ofMegabytes(5));
    MockMultipartFile file = new MockMultipartFile("file", "a.png", "image/png", PNG_BYTES);
    UploadResult result = service.store(file);
    assertThat(result.getUrl()).startsWith("/uploads/").endsWith(".png");
    Path stored = tempDir.resolve(result.getUrl().substring("/uploads/".length()));
    assertThat(stored).exists();
    assertThat(Files.readAllBytes(stored)).isEqualTo(PNG_BYTES);
  }

  @Test
  void rejectsPlainTextDisguisedAsPng() {
    UploadServiceImpl service = new UploadServiceImpl(tempDir.toString(), DataSize.ofMegabytes(5));
    MockMultipartFile file =
        new MockMultipartFile(
            "file", "fake.png", "image/png", "hello".getBytes(StandardCharsets.UTF_8));
    assertThatThrownBy(() -> service.store(file))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.UNSUPPORTED_MEDIA_TYPE);
  }

  @Test
  void rejectsPngDeclaredAsJpeg() {
    UploadServiceImpl service = new UploadServiceImpl(tempDir.toString(), DataSize.ofMegabytes(5));
    MockMultipartFile file = new MockMultipartFile("file", "wrong.jpg", "image/jpeg", PNG_BYTES);
    assertThatThrownBy(() -> service.store(file))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.UNSUPPORTED_MEDIA_TYPE);
  }

  @Test
  void acceptsValidWebpHeader() throws Exception {
    UploadServiceImpl service = new UploadServiceImpl(tempDir.toString(), DataSize.ofMegabytes(5));
    MockMultipartFile file = new MockMultipartFile("file", "a.webp", "image/webp", MIN_WEBP_BYTES);
    UploadResult result = service.store(file);
    assertThat(result.getUrl()).startsWith("/uploads/").endsWith(".webp");
    Path stored = tempDir.resolve(result.getUrl().substring("/uploads/".length()));
    assertThat(stored).exists();
  }
}
