package com.onion.codelab.common;

/** 业务错误码：code 为业务码，httpStatus 为对应 HTTP 状态，message 为默认中文提示。 */
public enum ErrorCode {
  SUCCESS(0, 200, "ok"),
  VALIDATION(40001, 400, "参数校验失败"),
  UNAUTHORIZED(40101, 401, "未认证"),
  FORBIDDEN(40301, 403, "无权限"),
  NOT_FOUND(40401, 404, "资源不存在"),
  CONFLICT(40901, 409, "资源冲突"),
  PAYLOAD_TOO_LARGE(41301, 413, "文件过大"),
  UNSUPPORTED_MEDIA_TYPE(41501, 415, "媒体类型不支持"),
  TOO_MANY_REQUESTS(42901, 429, "请求过于频繁"),
  INTERNAL(50000, 500, "服务器内部错误");

  private final int code;
  private final int httpStatus;
  private final String message;

  ErrorCode(int code, int httpStatus, String message) {
    this.code = code;
    this.httpStatus = httpStatus;
    this.message = message;
  }

  public int getCode() {
    return code;
  }

  public int getHttpStatus() {
    return httpStatus;
  }

  public String getMessage() {
    return message;
  }
}
