package com.onion.codelab.common;

import java.util.stream.Collectors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.MissingServletRequestParameterException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.multipart.MaxUploadSizeExceededException;

/** 全局异常处理：将业务异常、参数校验失败与未知异常统一转换为标准响应。 */
@RestControllerAdvice
public class GlobalExceptionHandler {

  private static final Logger log = LoggerFactory.getLogger(GlobalExceptionHandler.class);

  @ExceptionHandler(BizException.class)
  public ResponseEntity<ApiResponse<Void>> handleBiz(BizException exception) {
    ErrorCode errorCode = exception.getErrorCode();
    return ResponseEntity.status(errorCode.getHttpStatus())
        .body(ApiResponse.error(errorCode, exception.getMessage()));
  }

  @ExceptionHandler(MethodArgumentNotValidException.class)
  public ResponseEntity<ApiResponse<Void>> handleValidation(
      MethodArgumentNotValidException exception) {
    String message =
        exception.getBindingResult().getFieldErrors().stream()
            .map(error -> error.getField() + ": " + error.getDefaultMessage())
            .collect(Collectors.joining("; "));
    return ResponseEntity.status(ErrorCode.VALIDATION.getHttpStatus())
        .body(ApiResponse.error(ErrorCode.VALIDATION, message));
  }

  /** 唯一键冲突：并发写入时前置校验可能失效，由数据库兜底并统一转 40901。 */
  @ExceptionHandler(DuplicateKeyException.class)
  public ResponseEntity<ApiResponse<Void>> handleDuplicateKey(DuplicateKeyException exception) {
    log.warn("duplicate key: {}", exception.getMostSpecificCause().getMessage());
    return ResponseEntity.status(ErrorCode.CONFLICT.getHttpStatus())
        .body(ApiResponse.error(ErrorCode.CONFLICT, "资源唯一键冲突"));
  }

  /** 容器层文件超限（超出 multipart 上限）同样按 41301 返回。 */
  @ExceptionHandler(MaxUploadSizeExceededException.class)
  public ResponseEntity<ApiResponse<Void>> handleMaxUpload(
      MaxUploadSizeExceededException exception) {
    return ResponseEntity.status(ErrorCode.PAYLOAD_TOO_LARGE.getHttpStatus())
        .body(ApiResponse.error(ErrorCode.PAYLOAD_TOO_LARGE, null));
  }

  /** 缺少必填请求参数（如上传缺少 file）按参数校验失败处理。 */
  @ExceptionHandler(MissingServletRequestParameterException.class)
  public ResponseEntity<ApiResponse<Void>> handleMissingParameter(
      MissingServletRequestParameterException exception) {
    return ResponseEntity.status(ErrorCode.VALIDATION.getHttpStatus())
        .body(ApiResponse.error(ErrorCode.VALIDATION, exception.getParameterName() + " 不能为空"));
  }

  @ExceptionHandler(Exception.class)
  public ResponseEntity<ApiResponse<Void>> handleUnexpected(Exception exception) {
    log.error("unhandled exception", exception);
    return ResponseEntity.status(ErrorCode.INTERNAL.getHttpStatus())
        .body(ApiResponse.error(ErrorCode.INTERNAL, null));
  }
}
