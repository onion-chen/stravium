package com.onion.codelab.common;

/** 统一响应体：所有接口返回 {code,message,data,traceId}，traceId 便于链路排查。 */
public record ApiResponse<T>(int code, String message, T data, String traceId) {

  public static <T> ApiResponse<T> ok(T data) {
    return new ApiResponse<>(0, "ok", data, TraceId.current());
  }

  public static <T> ApiResponse<T> error(ErrorCode errorCode, String message) {
    String text = (message == null || message.isBlank()) ? errorCode.getMessage() : message;
    return new ApiResponse<>(errorCode.getCode(), text, null, TraceId.current());
  }
}
