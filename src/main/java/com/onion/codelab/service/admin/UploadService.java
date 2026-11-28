package com.onion.codelab.service.admin;

import com.onion.codelab.entity.admin.vo.UploadResult;
import java.io.IOException;
import org.springframework.web.multipart.MultipartFile;

/**
 * 图片上传业务接口：白名单类型 + 大小限制 + UUID 重命名 + 目录隔离。
 *
 * <p>落盘目录来自 UPLOAD_DIR（默认 ./uploads），对外 URL 固定为 /uploads/&lt;uuid&gt;.&lt;ext&gt;， 由 WebMvcConfig
 * 把该前缀映射到同一目录。
 */
public interface UploadService {

  /**
   * 校验并保存图片，返回可直接访问的相对 URL。
   *
   * @param file 上传的图片文件
   * @return 上传结果（相对 URL）
   * @throws IOException 读取或写入文件失败
   */
  UploadResult store(MultipartFile file) throws IOException;
}
