package com.gis.console.common;

/** 统一接口响应结构：{code, message, data, traceId}。 */
public record ApiResponse<T>(int code, String message, T data, String traceId) {

  public static <T> ApiResponse<T> ok(T data) {
    return new ApiResponse<>(
        ErrorCode.SUCCESS.getCode(), ErrorCode.SUCCESS.getMessage(), data, TraceId.current());
  }

  public static ApiResponse<Void> error(ErrorCode errorCode, String customMessage) {
    String msg =
        (customMessage == null || customMessage.isBlank()) ? errorCode.getMessage() : customMessage;
    return new ApiResponse<>(errorCode.getCode(), msg, null, TraceId.current());
  }
}
