package com.gis.console.service.gis;

import com.gis.console.entity.gis.vo.GeologyValidateView;
import org.springframework.web.multipart.MultipartFile;

/** 钻孔模板下载与质检预览服务接口。 */
public interface GeologyBoreholeService {

  /** 模板下载二进制载荷。 */
  record TemplateFile(String filename, String contentType, byte[] content) {}

  /** 生成标准钻孔模板（支持 zip / xlsx / csv）。 */
  TemplateFile generateTemplate(String format);

  /** 对上传文件或已存在数据集执行钻孔质检预览（二选一，显式 srid 必填）。 */
  GeologyValidateView validateUpload(MultipartFile file, Long datasetId, Integer srid);

  /** 按数据集 ID 从对象存储读取原始钻孔包并执行质检预览。 */
  GeologyValidateView validateDataset(Long datasetId, Integer srid);
}
