package com.onion.codelab.service.admin;

import com.onion.codelab.entity.admin.dto.GisDatasetCreateRequest;
import com.onion.codelab.entity.admin.dto.GisPresignUploadRequest;
import com.onion.codelab.entity.admin.vo.GisDatasetView;
import com.onion.codelab.entity.admin.vo.GisPresignUploadResponse;
import com.onion.codelab.entity.common.vo.PageResult;
import java.io.IOException;
import org.springframework.web.multipart.MultipartFile;

/** 管理端 GIS 数据集业务接口。 */
public interface GisDatasetAdminService {

  /** 分页查询数据集。 */
  PageResult<GisDatasetView> list(int page, int size, String status, String dataType);

  /** 查询单个数据集详情。 */
  GisDatasetView get(Long id);

  /** 创建数据集记录（通常在预签名上传完成后调用）。 */
  GisDatasetView create(GisDatasetCreateRequest request);

  /** 小文件直传至 gis-raw 并创建 processing 状态的数据集记录。 */
  GisDatasetView uploadRaw(String name, String dataType, MultipartFile file) throws IOException;

  /** 签发大文件预签名 PUT 上传地址。 */
  GisPresignUploadResponse presignUpload(GisPresignUploadRequest request);

  /** 删除数据集记录并尽力清理对象存储文件。 */
  void delete(Long id);
}
