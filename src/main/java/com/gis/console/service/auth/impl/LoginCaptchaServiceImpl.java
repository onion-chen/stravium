package com.gis.console.service.auth.impl;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.auth.vo.CaptchaResponse;
import com.gis.console.service.auth.LoginCaptchaService;
import com.gis.console.service.auth.LoginCaptchaStore;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.time.Duration;
import java.util.Base64;
import java.util.Locale;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/** 纯 Java SVG 登录图形验证码实现：无外部字体依赖，去混淆字符集，大小写不敏感且一次性消费。 */
@Service
public class LoginCaptchaServiceImpl implements LoginCaptchaService {

  private static final Duration DEFAULT_TTL = Duration.ofMinutes(5);
  private static final char[] CHAR_POOL = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ".toCharArray();
  private static final int CODE_LENGTH = 4;
  private static final int WIDTH = 120;
  private static final int HEIGHT = 40;
  private static final String[] TEXT_COLORS = {
    "#0f172a", "#1e3a8a", "#0f766e", "#334155", "#7c2d12", "#4c1d95"
  };
  private static final String[] LINE_COLORS = {"#94a3b8", "#64748b", "#38bdf8", "#818cf8"};
  private static final String INVALID_MESSAGE = "验证码错误或已过期";

  private final SecureRandom random = new SecureRandom();
  private final LoginCaptchaStore captchaStore;
  private final Duration ttl;

  public LoginCaptchaServiceImpl(
      LoginCaptchaStore captchaStore, @Value("${app.captcha.ttl:5m}") Duration ttl) {
    this.captchaStore = captchaStore;
    this.ttl = (ttl == null || ttl.isZero() || ttl.isNegative()) ? DEFAULT_TTL : ttl;
  }

  @Override
  public CaptchaResponse generate() {
    String code = randomCode();
    String captchaId = UUID.randomUUID().toString().replace("-", "");
    captchaStore.save(captchaId, code, ttl);
    String svg = renderSvg(code);
    String encoded = Base64.getEncoder().encodeToString(svg.getBytes(StandardCharsets.UTF_8));
    return new CaptchaResponse(captchaId, "data:image/svg+xml;base64," + encoded, ttl.toSeconds());
  }

  @Override
  public void verifyAndConsume(String captchaId, String captchaCode) {
    if (captchaId == null || captchaId.isBlank() || captchaCode == null || captchaCode.isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, INVALID_MESSAGE);
    }
    String expected = captchaStore.consume(captchaId.trim());
    if (expected == null || !expected.equalsIgnoreCase(captchaCode.trim())) {
      throw new BizException(ErrorCode.VALIDATION, INVALID_MESSAGE);
    }
  }

  private String randomCode() {
    char[] chars = new char[CODE_LENGTH];
    for (int i = 0; i < CODE_LENGTH; i++) {
      chars[i] = CHAR_POOL[random.nextInt(CHAR_POOL.length)];
    }
    return new String(chars);
  }

  private String renderSvg(String code) {
    StringBuilder sb = new StringBuilder(1024);
    sb.append("<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"")
        .append(WIDTH)
        .append("\" height=\"")
        .append(HEIGHT)
        .append("\" viewBox=\"0 0 ")
        .append(WIDTH)
        .append(' ')
        .append(HEIGHT)
        .append("\">");
    sb.append("<defs><linearGradient id=\"bg\" x1=\"0\" y1=\"0\" x2=\"1\" y2=\"1\">")
        .append("<stop offset=\"0%\" stop-color=\"#f1f5f9\"/>")
        .append("<stop offset=\"100%\" stop-color=\"#e2e8f0\"/>")
        .append("</linearGradient></defs>");
    sb.append("<rect width=\"")
        .append(WIDTH)
        .append("\" height=\"")
        .append(HEIGHT)
        .append("\" rx=\"6\" fill=\"url(#bg)\"/>");

    int lineCount = 3 + random.nextInt(3);
    for (int i = 0; i < lineCount; i++) {
      int x1 = random.nextInt(25);
      int y1 = 4 + random.nextInt(HEIGHT - 8);
      int cx = 30 + random.nextInt(60);
      int cy = random.nextInt(HEIGHT);
      int x2 = WIDTH - random.nextInt(25);
      int y2 = 4 + random.nextInt(HEIGHT - 8);
      String color = LINE_COLORS[random.nextInt(LINE_COLORS.length)];
      sb.append(
          String.format(
              Locale.ROOT,
              "<path d=\"M%d %d Q%d %d %d %d\" fill=\"none\" stroke=\"%s\" stroke-width=\"1.2\""
                  + " opacity=\"0.55\"/>",
              x1,
              y1,
              cx,
              cy,
              x2,
              y2,
              color));
    }

    int dotCount = 15 + random.nextInt(6);
    for (int i = 0; i < dotCount; i++) {
      int dx = 4 + random.nextInt(WIDTH - 8);
      int dy = 4 + random.nextInt(HEIGHT - 8);
      double radius = 0.8 + random.nextDouble() * 1.1;
      String color = LINE_COLORS[random.nextInt(LINE_COLORS.length)];
      sb.append(
          String.format(
              Locale.ROOT,
              "<circle cx=\"%d\" cy=\"%d\" r=\"%.1f\" fill=\"%s\" opacity=\"0.5\"/>",
              dx,
              dy,
              radius,
              color));
    }

    for (int i = 0; i < code.length(); i++) {
      int x = 18 + i * 26 + random.nextInt(5) - 2;
      int y = 26 + random.nextInt(7) - 3;
      int rotate = random.nextInt(33) - 16;
      int fontSize = 21 + random.nextInt(4);
      String color = TEXT_COLORS[random.nextInt(TEXT_COLORS.length)];
      sb.append(
          String.format(
              Locale.ROOT,
              "<text x=\"%d\" y=\"%d\" fill=\"%s\" font-family=\"monospace,sans-serif\""
                  + " font-size=\"%d\" font-weight=\"700\" text-anchor=\"middle\""
                  + " transform=\"rotate(%d %d %d)\">%c</text>",
              x,
              y,
              color,
              fontSize,
              rotate,
              x,
              y,
              code.charAt(i)));
    }

    sb.append("</svg>");
    return sb.toString();
  }
}
