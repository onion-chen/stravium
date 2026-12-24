package com.gis.console.service.auth.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.auth.vo.CaptchaResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Base64;
import java.util.concurrent.atomic.AtomicLong;
import org.junit.jupiter.api.Test;

/** 登录图形验证码单元测试（使用可控时钟内存存储）。 */
class LoginCaptchaServiceTest {

  private static final String SVG_DATA_URL_PREFIX = "data:image/svg+xml;base64,";

  @Test
  void generateProducesValidSvgDataUrlAndExpiresIn() {
    InMemoryLoginCaptchaStore store = new InMemoryLoginCaptchaStore();
    LoginCaptchaServiceImpl service = new LoginCaptchaServiceImpl(store, Duration.ofMinutes(5));

    CaptchaResponse response = service.generate();

    assertThat(response.captchaId()).hasSize(32).matches("^[0-9a-f]{32}$");
    assertThat(response.expiresIn()).isEqualTo(300L);
    assertThat(response.imageDataUrl()).startsWith(SVG_DATA_URL_PREFIX);

    String svg =
        new String(
            Base64.getDecoder()
                .decode(response.imageDataUrl().substring(SVG_DATA_URL_PREFIX.length())),
            StandardCharsets.UTF_8);
    assertThat(svg).contains("<svg").contains("</svg>");
    assertThat(store.size()).isEqualTo(1);
  }

  @Test
  void verifyIsCaseInsensitiveAndOneTimeUse() {
    InMemoryLoginCaptchaStore store = new InMemoryLoginCaptchaStore();
    LoginCaptchaServiceImpl service = new LoginCaptchaServiceImpl(store, Duration.ofMinutes(5));

    store.save("cid-1", "AB29", Duration.ofMinutes(5));

    service.verifyAndConsume("cid-1", "ab29");
    assertThat(store.size()).isZero();

    assertThatThrownBy(() -> service.verifyAndConsume("cid-1", "AB29"))
        .isInstanceOf(BizException.class)
        .extracting(ex -> ((BizException) ex).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void wrongCodeConsumesAndInvalidatesCaptchaImmediately() {
    InMemoryLoginCaptchaStore store = new InMemoryLoginCaptchaStore();
    LoginCaptchaServiceImpl service = new LoginCaptchaServiceImpl(store, Duration.ofMinutes(5));

    store.save("cid-2", "XY78", Duration.ofMinutes(5));

    assertThatThrownBy(() -> service.verifyAndConsume("cid-2", "0000"))
        .isInstanceOf(BizException.class)
        .extracting(ex -> ((BizException) ex).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
    assertThat(store.size()).isZero();

    assertThatThrownBy(() -> service.verifyAndConsume("cid-2", "XY78"))
        .isInstanceOf(BizException.class)
        .extracting(ex -> ((BizException) ex).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void expiredCaptchaThrowsValidationError() {
    AtomicLong clock = new AtomicLong(0L);
    InMemoryLoginCaptchaStore store = new InMemoryLoginCaptchaStore(10, clock::get);
    LoginCaptchaServiceImpl service = new LoginCaptchaServiceImpl(store, Duration.ofMinutes(5));

    store.save("cid-3", "MN45", Duration.ofMinutes(5));
    clock.addAndGet(Duration.ofMinutes(5).toNanos());

    assertThatThrownBy(() -> service.verifyAndConsume("cid-3", "MN45"))
        .isInstanceOf(BizException.class)
        .extracting(ex -> ((BizException) ex).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }
}
