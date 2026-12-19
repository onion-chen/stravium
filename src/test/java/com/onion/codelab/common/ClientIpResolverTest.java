package com.onion.codelab.common;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;

class ClientIpResolverTest {

  @Test
  void untrustedRemoteIgnoresRealIpHeader() {
    MockHttpServletRequest request = new MockHttpServletRequest();
    request.setRemoteAddr("10.0.0.5");
    request.addHeader("X-Real-IP", "1.2.3.4");
    assertThat(ClientIpResolver.resolve(request)).isEqualTo("10.0.0.5");
  }

  @Test
  void loopbackRemoteTrustsRealIpHeader() {
    MockHttpServletRequest request = new MockHttpServletRequest();
    request.setRemoteAddr("127.0.0.1");
    request.addHeader("X-Real-IP", "1.2.3.4");
    assertThat(ClientIpResolver.resolve(request)).isEqualTo("1.2.3.4");
  }

  @Test
  void loopbackWithoutRealIpFallsBackToRemoteAddr() {
    MockHttpServletRequest request = new MockHttpServletRequest();
    request.setRemoteAddr("127.0.0.1");
    assertThat(ClientIpResolver.resolve(request)).isEqualTo("127.0.0.1");
  }

  @Test
  void forwardedForHeaderIsIgnored() {
    MockHttpServletRequest request = new MockHttpServletRequest();
    request.setRemoteAddr("127.0.0.1");
    request.addHeader("X-Forwarded-For", "9.9.9.9");
    assertThat(ClientIpResolver.resolve(request)).isEqualTo("127.0.0.1");
  }

  @Test
  void configuredIpv4AndIpv6CidrMatchTrustedProxies() {
    ClientIpResolver resolver = new ClientIpResolver("10.244.0.0/16, 172.16.0.1/32, fd00::/8");

    MockHttpServletRequest insideV4 = new MockHttpServletRequest();
    insideV4.setRemoteAddr("10.244.12.34");
    insideV4.addHeader("X-Real-IP", "203.0.113.8");
    assertThat(resolver.resolveClientIp(insideV4)).isEqualTo("203.0.113.8");

    MockHttpServletRequest outsideV4 = new MockHttpServletRequest();
    outsideV4.setRemoteAddr("10.245.1.1");
    outsideV4.addHeader("X-Real-IP", "203.0.113.8");
    assertThat(resolver.resolveClientIp(outsideV4)).isEqualTo("10.245.1.1");

    MockHttpServletRequest insideV6 = new MockHttpServletRequest();
    insideV6.setRemoteAddr("fd12:3456::1");
    insideV6.addHeader("X-Real-IP", "198.51.100.7");
    assertThat(resolver.resolveClientIp(insideV6)).isEqualTo("198.51.100.7");
  }
}
