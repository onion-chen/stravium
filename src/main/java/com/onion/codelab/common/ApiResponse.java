package com.onion.codelab.common;

public record ApiResponse<T>(int code, String message, T data, String traceId) {

  public static <T> ApiResponse<T> ok(T data) {
    return new ApiResponse<>(0, "ok", data, TraceId.current());
  }

  public static <T> ApiResponse<T> error(ErrorCode errorCode, String message) {
    String text = (message == null || message.isBlank()) ? errorCode.getMessage() : message;
    return new ApiResponse<>(errorCode.getCode(), text, null, TraceId.current());
  }
}
