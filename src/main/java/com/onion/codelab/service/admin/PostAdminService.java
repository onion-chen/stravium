package com.onion.codelab.service.admin;

import com.onion.codelab.entity.admin.dto.LocationSaveRequest;
import com.onion.codelab.entity.admin.dto.PostSaveRequest;
import com.onion.codelab.entity.admin.vo.LocationView;
import com.onion.codelab.entity.admin.vo.PostAdminDetail;
import com.onion.codelab.entity.admin.vo.PostAdminItem;
import com.onion.codelab.entity.common.vo.PageResult;

/**
 * 管理端文章业务接口：全状态分页、草稿写入、发布/下线、删除、标签重建与足迹点 upsert。
 *
 * <p>业务规则：阅读时长按 max(1, ceil(正文字符数 / 400)) 计算；slug 冲突返回 40901； 标签按名称 upsert 后整体重建
 * post_tags，避免逐条比对差异。
 */
public interface PostAdminService {

  /**
   * 全状态分页查询。
   *
   * @param page 页码
   * @param size 每页条数
   * @param status 状态筛选，空表示不过滤
   * @param q 标题/摘要/正文关键词，空表示不过滤
   * @param tag 标签 slug，空表示不过滤
   * @return 分页结果
   */
  PageResult<PostAdminItem> list(int page, int size, String status, String q, String tag);

  /**
   * 新建文章：默认草稿，状态与发布时间保持一致。
   *
   * @param request 文章保存请求
   * @return 新建后的文章详情
   */
  PostAdminDetail create(PostSaveRequest request);

  /**
   * 更新文章元信息与正文，slug 变更时同样做唯一性校验。
   *
   * @param id 文章主键
   * @param request 文章保存请求
   * @return 更新后的文章详情
   */
  PostAdminDetail update(long id, PostSaveRequest request);

  /**
   * 发布：置 published 并写入发布时间（已有发布时间则保留）。
   *
   * @param id 文章主键
   * @return 发布后的文章详情
   */
  PostAdminDetail publish(long id);

  /**
   * 下线：置 draft 并清空发布时间，前台列表与足迹点随即不再返回该文章。
   *
   * @param id 文章主键
   * @return 下线后的文章详情
   */
  PostAdminDetail unpublish(long id);

  /**
   * 删除文章：post_tags 与 post_locations 由数据库外键级联清理。
   *
   * @param id 文章主键
   */
  void delete(long id);

  /**
   * 设置足迹点：存在则更新，不存在则插入；geom 由数据库触发器依据经纬度生成。
   *
   * @param id 文章主键
   * @param request 足迹点保存请求
   * @return 足迹点视图
   */
  LocationView upsertLocation(long id, LocationSaveRequest request);

  /**
   * 查询管理端文章详情（含正文与标签名）。
   *
   * @param id 文章主键
   * @return 文章详情
   */
  PostAdminDetail detail(long id);
}
