package com.onion.codelab.controller.admin;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.entity.admin.vo.UploadResult;
import com.onion.codelab.service.admin.UploadService;
import java.io.IOException;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

/** 管理端上传接口：仅接收图片，返回 /uploads/&lt;uuid&gt;.&lt;ext&gt;。 */
@RestController
@RequestMapping("/api/v1/admin/upload")
public class AdminUploadController {

  private final UploadService uploadService;

  public AdminUploadController(UploadService uploadService) {
    this.uploadService = uploadService;
  }

  /** 图片上传：类型不符 41501，超限 41301。 */
  @PostMapping
  public ApiResponse<UploadResult> upload(@RequestParam("file") MultipartFile file)
      throws IOException {
    return ApiResponse.ok(uploadService.store(file));
  }
}
