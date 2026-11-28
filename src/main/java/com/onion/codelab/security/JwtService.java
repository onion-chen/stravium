package com.onion.codelab.security;

import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtException;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.Date;
import java.util.Optional;
import javax.crypto.SecretKey;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/**
 * JWT 服务：使用 HS256 签发与校验无状态令牌。
 *
 * <p>密钥只从环境变量 JWT_SECRET 注入（application.yml 中映射为 app.jwt.secret），长度不足 32 字节时启动即失败， 避免弱密钥进入运行环境。
 */
@Service
public class JwtService {

  /** HS256 要求密钥至少 256 位，即 32 字节。 */
  private static final int MIN_SECRET_BYTES = 32;

  private final SecretKey secretKey;
  private final Duration ttl;

  public JwtService(
      @Value("${app.jwt.secret:}") String secret, @Value("${app.jwt.ttl:2h}") Duration ttl) {
    byte[] keyBytes = secret == null ? new byte[0] : secret.getBytes(StandardCharsets.UTF_8);
    if (keyBytes.length < MIN_SECRET_BYTES) {
      // 未配置或过于简单的密钥不允许启动，防止令牌可被伪造
      throw new IllegalStateException("环境变量 JWT_SECRET 缺失或不足 32 字节，无法启动");
    }
    this.secretKey = Keys.hmacShaKeyFor(keyBytes);
    this.ttl = ttl;
  }

  /** 为指定管理员签发令牌，subject 存用户名。 */
  public String issueToken(String username) {
    Instant now = Instant.now();
    return Jwts.builder()
        .subject(username)
        .issuedAt(Date.from(now))
        .expiration(Date.from(now.plus(ttl)))
        .signWith(secretKey, Jwts.SIG.HS256)
        .compact();
  }

  /** 解析令牌中的用户名；签名错误、过期或格式非法时返回空，交由安全链按未认证处理。 */
  public Optional<String> parseUsername(String token) {
    if (token == null || token.isBlank()) {
      return Optional.empty();
    }
    try {
      Claims claims =
          Jwts.parser().verifyWith(secretKey).build().parseSignedClaims(token).getPayload();
      String subject = claims.getSubject();
      return (subject == null || subject.isBlank()) ? Optional.empty() : Optional.of(subject);
    } catch (JwtException | IllegalArgumentException exception) {
      return Optional.empty();
    }
  }

  /** 令牌有效期秒数，用于登录响应中的 expiresIn。 */
  public long expiresInSeconds() {
    return ttl.toSeconds();
  }
}
