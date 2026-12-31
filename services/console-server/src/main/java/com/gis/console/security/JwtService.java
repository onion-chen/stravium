package com.gis.console.security;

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
import org.springframework.stereotype.Component;

/** HS256 JWT 签发与校验服务，启动时强制校验密钥长度不少于 32 字节。 */
@Component
public class JwtService {

  private static final int MIN_SECRET_BYTES = 32;

  private final SecretKey secretKey;
  private final Duration ttl;

  public JwtService(
      @Value("${app.jwt.secret:}") String secret, @Value("${app.jwt.ttl:2h}") Duration ttl) {
    byte[] bytes = secret == null ? new byte[0] : secret.getBytes(StandardCharsets.UTF_8);
    if (bytes.length < MIN_SECRET_BYTES) {
      throw new IllegalStateException("JWT_SECRET 长度必须不少于 32 字节");
    }
    this.secretKey = Keys.hmacShaKeyFor(bytes);
    this.ttl = ttl;
  }

  public String issueToken(String username) {
    Instant now = Instant.now();
    return Jwts.builder()
        .subject(username)
        .issuedAt(Date.from(now))
        .expiration(Date.from(now.plus(ttl)))
        .signWith(secretKey)
        .compact();
  }

  public Optional<String> parseUsername(String token) {
    if (token == null || token.isBlank()) {
      return Optional.empty();
    }
    try {
      Claims claims =
          Jwts.parser().verifyWith(secretKey).build().parseSignedClaims(token).getPayload();
      return Optional.ofNullable(claims.getSubject()).filter(sub -> !sub.isBlank());
    } catch (JwtException | IllegalArgumentException ex) {
      return Optional.empty();
    }
  }

  public long getTtlSeconds() {
    return ttl.toSeconds();
  }
}
