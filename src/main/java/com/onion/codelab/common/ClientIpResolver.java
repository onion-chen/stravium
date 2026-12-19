package com.onion.codelab.common;

import jakarta.servlet.http.HttpServletRequest;
import java.net.InetAddress;
import java.net.UnknownHostException;
import java.util.ArrayList;
import java.util.List;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * 客户端 IP 解析工具：支持配置可信反向代理 CIDR 网段。
 *
 * <p>单机部署下仅信任回环地址（nginx 会用 {@code $remote_addr} 覆盖 {@code X-Real-IP}）；集群部署下可通过 {@code
 * app.security.trusted-proxies} 配置 Ingress / APISIX / SLB 网段。由于 {@code X-Forwarded-For}
 * 首段可由客户端伪造，本类完全不读取该请求头。
 */
@Component
public class ClientIpResolver {

  private static final String REAL_IP_HEADER = "X-Real-IP";
  private static final ClientIpResolver DEFAULT_RESOLVER =
      new ClientIpResolver("127.0.0.0/8,::1/128");

  private final List<CidrBlock> trustedBlocks;

  @Autowired
  public ClientIpResolver(
      @Value("${app.security.trusted-proxies:127.0.0.0/8,::1/128}") String trustedProxies) {
    this.trustedBlocks = parseBlocks(trustedProxies);
  }

  /** 使用当前配置的可信代理网段解析真实客户端 IP。 */
  public String resolveClientIp(HttpServletRequest request) {
    String remote = request.getRemoteAddr();
    if (isTrustedRemote(remote)) {
      String realIp = request.getHeader(REAL_IP_HEADER);
      if (realIp != null && !realIp.isBlank()) {
        return realIp.trim();
      }
    }
    return remote;
  }

  /** 判断直连来源地址是否命中可信反向代理 CIDR。 */
  public boolean isTrustedRemote(String addr) {
    if (addr == null || addr.isBlank()) {
      return false;
    }
    InetAddress parsed = parseLiteralIp(addr.trim());
    if (parsed == null) {
      return false;
    }
    for (CidrBlock block : trustedBlocks) {
      if (block.matches(parsed)) {
        return true;
      }
    }
    return false;
  }

  /** 静态兼容方法：按默认回环网段（127.0.0.0/8, ::1/128）解析客户端 IP。 */
  public static String resolve(HttpServletRequest request) {
    return DEFAULT_RESOLVER.resolveClientIp(request);
  }

  /** 包级静态兼容方法：按默认回环网段判断是否为可信代理。 */
  static boolean isTrustedProxy(String addr) {
    return DEFAULT_RESOLVER.isTrustedRemote(addr);
  }

  private static List<CidrBlock> parseBlocks(String raw) {
    if (raw == null || raw.isBlank()) {
      return List.of();
    }
    List<CidrBlock> result = new ArrayList<>();
    for (String token : raw.split(",")) {
      String trimmed = token.trim();
      if (!trimmed.isEmpty()) {
        result.add(CidrBlock.parse(trimmed));
      }
    }
    return List.copyOf(result);
  }

  /** 解析纯 IP 字面量，避免触发 DNS 反查阻塞请求。 */
  private static InetAddress parseLiteralIp(String addr) {
    if (addr.isEmpty() || addr.length() > 64) {
      return null;
    }
    boolean hasHexOrColon = false;
    for (int i = 0; i < addr.length(); i++) {
      char ch = addr.charAt(i);
      if (!((ch >= '0' && ch <= '9')
          || (ch >= 'a' && ch <= 'f')
          || (ch >= 'A' && ch <= 'F')
          || ch == '.'
          || ch == ':')) {
        return null;
      }
      if (ch == ':') {
        hasHexOrColon = true;
      }
    }
    if (!hasHexOrColon && addr.indexOf('.') < 0) {
      return null;
    }
    try {
      return InetAddress.getByName(addr);
    } catch (UnknownHostException ex) {
      return null;
    }
  }

  private static final class CidrBlock {
    private final byte[] network;
    private final int prefixLength;

    private CidrBlock(byte[] network, int prefixLength) {
      this.network = network;
      this.prefixLength = prefixLength;
    }

    private static CidrBlock parse(String cidr) {
      int slash = cidr.indexOf('/');
      String ipPart = slash < 0 ? cidr : cidr.substring(0, slash);
      InetAddress addr = parseLiteralIp(ipPart);
      if (addr == null) {
        throw new IllegalArgumentException("非法的可信代理地址: " + cidr);
      }
      byte[] bytes = addr.getAddress();
      int maxBits = bytes.length * 8;
      int prefix = slash < 0 ? maxBits : Integer.parseInt(cidr.substring(slash + 1));
      if (prefix < 0 || prefix > maxBits) {
        throw new IllegalArgumentException("非法的可信代理掩码长度: " + cidr);
      }
      return new CidrBlock(bytes, prefix);
    }

    private boolean matches(InetAddress candidate) {
      byte[] target = candidate.getAddress();
      if (target.length != network.length) {
        return false;
      }
      int fullBytes = prefixLength / 8;
      for (int i = 0; i < fullBytes; i++) {
        if (target[i] != network[i]) {
          return false;
        }
      }
      int remainder = prefixLength % 8;
      if (remainder == 0) {
        return true;
      }
      int mask = (0xFF << (8 - remainder)) & 0xFF;
      return (target[fullBytes] & mask) == (network[fullBytes] & mask);
    }
  }
}
