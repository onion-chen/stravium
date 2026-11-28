package com.onion.codelab.service.admin.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.entity.admin.Tag;
import com.onion.codelab.entity.admin.dto.TagSaveRequest;
import com.onion.codelab.entity.admin.vo.TagAdminView;
import com.onion.codelab.mapper.admin.TagMapper;
import com.onion.codelab.service.admin.TagAdminService;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 管理端标签业务：名称与 slug 均需全局唯一，删除依赖外键级联清理 post_tags。 */
@Service
public class TagAdminServiceImpl implements TagAdminService {

  private final TagMapper tagMapper;

  public TagAdminServiceImpl(TagMapper tagMapper) {
    this.tagMapper = tagMapper;
  }

  /** 新建标签。 */
  @Override
  @Transactional
  public TagAdminView create(TagSaveRequest request) {
    String name = request.getName().trim();
    String slug = request.getSlug().trim();
    ensureUnique(name, slug, null);
    Tag tag = new Tag();
    tag.setName(name);
    tag.setSlug(slug);
    tagMapper.insert(tag);
    return toView(tag);
  }

  /** 更新标签名称与 slug。 */
  @Override
  @Transactional
  public TagAdminView update(long id, TagSaveRequest request) {
    Tag existing = requireTag(id);
    String name = request.getName().trim();
    String slug = request.getSlug().trim();
    ensureUnique(name, slug, id);
    existing.setName(name);
    existing.setSlug(slug);
    tagMapper.updateById(existing);
    return toView(existing);
  }

  /** 删除标签：关联的文章-标签记录由数据库 ON DELETE CASCADE 清理。 */
  @Override
  @Transactional
  public void delete(long id) {
    requireTag(id);
    tagMapper.deleteById(id);
  }

  /** 校验名称与 slug 唯一，excludeId 用于更新时排除自身。 */
  private void ensureUnique(String name, String slug, Long excludeId) {
    LambdaQueryWrapper<Tag> byName = new LambdaQueryWrapper<Tag>().eq(Tag::getName, name);
    LambdaQueryWrapper<Tag> bySlug = new LambdaQueryWrapper<Tag>().eq(Tag::getSlug, slug);
    if (excludeId != null) {
      byName.ne(Tag::getId, excludeId);
      bySlug.ne(Tag::getId, excludeId);
    }
    if (tagMapper.selectCount(byName) > 0) {
      throw new BizException(ErrorCode.CONFLICT, "标签名已存在：" + name);
    }
    if (tagMapper.selectCount(bySlug) > 0) {
      throw new BizException(ErrorCode.CONFLICT, "标签 slug 已存在：" + slug);
    }
  }

  /** 按主键取标签，不存在返回 40401。 */
  private Tag requireTag(long id) {
    Tag tag = tagMapper.selectById(id);
    if (tag == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "标签不存在");
    }
    return tag;
  }

  /** 实体转视图。 */
  private static TagAdminView toView(Tag tag) {
    return new TagAdminView(tag.getId(), tag.getName(), tag.getSlug());
  }
}
