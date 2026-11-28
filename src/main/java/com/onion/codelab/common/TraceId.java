package com.onion.codelab.common;

import org.slf4j.MDC;

/** TraceId 工具：从 MDC 读取当前请求的链路标识。 */
public final class TraceId {

  public static final String MDC_KEY = "traceId";

  private TraceId() {}

  public static String current() {
    String value = MDC.get(MDC_KEY);
    return value == null ? "" : value;
  }
}
