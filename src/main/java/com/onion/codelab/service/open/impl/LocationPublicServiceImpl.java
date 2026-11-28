package com.onion.codelab.service.open.impl;

import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.entity.open.dto.Bbox;
import com.onion.codelab.entity.open.vo.LocationItem;
import com.onion.codelab.mapper.open.LocationReadMapper;
import com.onion.codelab.service.open.LocationPublicService;
import java.util.List;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 公开足迹点业务：解析并校验 bbox，转交空间查询。 */
@Service
public class LocationPublicServiceImpl implements LocationPublicService {

  private static final double MAX_LNG = 180.0;
  private static final double MAX_LAT = 90.0;

  private final LocationReadMapper locationReadMapper;

  public LocationPublicServiceImpl(LocationReadMapper locationReadMapper) {
    this.locationReadMapper = locationReadMapper;
  }

  /**
   * 查询已发布文章的足迹点。
   *
   * @param bbox 视野范围 minLng,minLat,maxLng,maxLat；为空表示返回全部
   */
  @Override
  @Transactional(readOnly = true)
  public List<LocationItem> listPublished(String bbox) {
    if (bbox == null || bbox.isBlank()) {
      return locationReadMapper.selectPublishedLocations(null, null, null, null);
    }
    Bbox box = parseBbox(bbox);
    return locationReadMapper.selectPublishedLocations(
        box.minLng(), box.minLat(), box.maxLng(), box.maxLat());
  }

  /** 解析 bbox 字符串为四至坐标，格式或范围非法时抛出参数校验异常。 */
  private static Bbox parseBbox(String raw) {
    String[] parts = raw.split(",");
    if (parts.length != 4) {
      throw new BizException(ErrorCode.VALIDATION, "bbox 参数格式应为 minLng,minLat,maxLng,maxLat");
    }
    double[] values = new double[4];
    for (int i = 0; i < parts.length; i++) {
      try {
        values[i] = Double.parseDouble(parts[i].trim());
      } catch (NumberFormatException exception) {
        throw new BizException(ErrorCode.VALIDATION, "bbox 参数含非数字内容");
      }
    }
    double minLng = values[0];
    double minLat = values[1];
    double maxLng = values[2];
    double maxLat = values[3];
    // 经纬度必须落在合法区间，且西南角小于东北角，否则 ST_MakeEnvelope 可能返回空几何
    if (Math.abs(minLng) > MAX_LNG
        || Math.abs(maxLng) > MAX_LNG
        || Math.abs(minLat) > MAX_LAT
        || Math.abs(maxLat) > MAX_LAT) {
      throw new BizException(ErrorCode.VALIDATION, "bbox 经纬度超出取值范围");
    }
    if (minLng >= maxLng || minLat >= maxLat) {
      throw new BizException(ErrorCode.VALIDATION, "bbox 需满足 minLng<maxLng 且 minLat<maxLat");
    }
    return new Bbox(minLng, minLat, maxLng, maxLat);
  }
}
