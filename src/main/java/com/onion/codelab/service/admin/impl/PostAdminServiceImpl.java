package com.onion.codelab.service.admin.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.common.page.PageQuery;
import com.onion.codelab.common.page.PageUtils;
import com.onion.codelab.entity.admin.Post;
import com.onion.codelab.entity.admin.PostLocation;
import com.onion.codelab.entity.admin.PostTag;
import com.onion.codelab.entity.admin.Tag;
import com.onion.codelab.entity.admin.dto.LocationSaveRequest;
import com.onion.codelab.entity.admin.dto.PostSaveRequest;
import com.onion.codelab.entity.admin.vo.LocationView;
import com.onion.codelab.entity.admin.vo.PostAdminDetail;
import com.onion.codelab.entity.admin.vo.PostAdminItem;
import com.onion.codelab.entity.common.vo.PageResult;
import com.onion.codelab.mapper.admin.PostLocationMapper;
import com.onion.codelab.mapper.admin.PostMapper;
import com.onion.codelab.mapper.admin.PostTagMapper;
import com.onion.codelab.mapper.admin.TagMapper;
import com.onion.codelab.service.admin.PostAdminService;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HexFormat;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * 管理端文章业务：全状态分页、草稿写入、发布/下线、删除、标签重建与足迹点 upsert。
 *
 * <p>业务规则：阅读时长按 max(1, ceil(正文字符数 / 400)) 计算；slug 冲突返回 40901； 标签按名称 upsert 后整体重建
 * post_tags，避免逐条比对差异。
 */
@Service
public class PostAdminServiceImpl implements PostAdminService {

  /** 阅读速度：每分钟约 400 字。 */
  private static final int CHARS_PER_MINUTE = 400;

  private static final String STATUS_DRAFT = "draft";
  private static final String STATUS_PUBLISHED = "published";

  private final PostMapper postMapper;
  private final TagMapper tagMapper;
  private final PostTagMapper postTagMapper;
  private final PostLocationMapper postLocationMapper;

  public PostAdminServiceImpl(
      PostMapper postMapper,
      TagMapper tagMapper,
      PostTagMapper postTagMapper,
      PostLocationMapper postLocationMapper) {
    this.postMapper = postMapper;
    this.tagMapper = tagMapper;
    this.postTagMapper = postTagMapper;
    this.postLocationMapper = postLocationMapper;
  }

  /**
   * 全状态分页查询。
   *
   * @param status 状态筛选，空表示不过滤
   * @param q 标题/摘要/正文关键词，空表示不过滤
   * @param tag 标签 slug，空表示不过滤
   */
  @Override
  @Transactional(readOnly = true)
  public PageResult<PostAdminItem> list(int page, int size, String status, String q, String tag) {
    // 公共分页：PageQuery 统一兜底页码/页大小
    PageQuery query = PageQuery.of(page, size);
    String safeStatus = trimToNull(status);
    if (safeStatus != null) {
      requireValidStatus(safeStatus);
    }
    String safeQ = trimToNull(q);
    String safeTag = trimToNull(tag);

    LambdaQueryWrapper<Post> wrapper = new LambdaQueryWrapper<>();
    wrapper.eq(safeStatus != null, Post::getStatus, safeStatus);
    // 关键词同时匹配标题、摘要与正文，与公开端检索口径保持一致
    if (safeQ != null) {
      wrapper.and(condition ->
          condition
              .like(Post::getTitle, safeQ)
              .or()
              .like(Post::getSummary, safeQ)
              .or()
              .like(Post::getContentMd, safeQ));
    }
    if (safeTag != null) {
      // 标签过滤用 EXISTS 子查询，参数以 {0} 占位由 MyBatis 预编译绑定，避免注入
      wrapper.apply(
          "EXISTS (SELECT 1 FROM post_tags pt JOIN tags t ON t.id = pt.tag_id"
              + " WHERE pt.post_id = posts.id AND t.slug = {0})",
          safeTag);
    }
    wrapper.orderByDesc(Post::getUpdatedAt).orderByDesc(Post::getId);

    IPage<Post> result = postMapper.selectPage(query.toPage(), wrapper);
    return PageUtils.of(result, PostAdminServiceImpl::toItem);
  }

  /** 新建文章：默认草稿，状态与发布时间保持一致。 */
  @Override
  @Transactional
  public PostAdminDetail create(PostSaveRequest request) {
    String slug = request.getSlug().trim();
    ensureSlugAvailable(slug, null);
    String status = request.getStatus() == null ? STATUS_DRAFT : request.getStatus().trim();
    requireValidStatus(status);

    OffsetDateTime now = OffsetDateTime.now();
    Post post = new Post();
    post.setSlug(slug);
    post.setTitle(request.getTitle().trim());
    post.setSummary(request.getSummary().trim());
    post.setContentMd(request.getContentMd());
    post.setCoverUrl(trimToNull(request.getCoverUrl()));
    post.setStatus(status);
    // 发布态必须有发布时间，草稿保持为空
    post.setPublishedAt(STATUS_PUBLISHED.equals(status) ? now : null);
    post.setViewCount(0L);
    post.setReadingMinutes(calculateReadingMinutes(request.getContentMd()));
    post.setUpdatedAt(now);
    postMapper.insert(post);

    replaceTags(post.getId(), request.getTags());
    return detail(post.getId());
  }

  /** 更新文章元信息与正文，slug 变更时同样做唯一性校验。 */
  @Override
  @Transactional
  public PostAdminDetail update(long id, PostSaveRequest request) {
    Post existing = requirePost(id);
    String slug = request.getSlug().trim();
    ensureSlugAvailable(slug, id);
    String status = request.getStatus() == null ? existing.getStatus() : request.getStatus().trim();
    requireValidStatus(status);

    OffsetDateTime now = OffsetDateTime.now();
    OffsetDateTime publishedAt;
    if (STATUS_PUBLISHED.equals(status)) {
      // 已发布文章更新时间不重置首次发布时间
      publishedAt =
          STATUS_PUBLISHED.equals(existing.getStatus()) && existing.getPublishedAt() != null
              ? existing.getPublishedAt()
              : now;
    } else {
      publishedAt = null;
    }

    // 使用 UpdateWrapper 显式赋值，允许把 cover_url、published_at 清空
    postMapper.update(
        null,
        new LambdaUpdateWrapper<Post>()
            .eq(Post::getId, id)
            .set(Post::getSlug, slug)
            .set(Post::getTitle, request.getTitle().trim())
            .set(Post::getSummary, request.getSummary().trim())
            .set(Post::getContentMd, request.getContentMd())
            .set(Post::getCoverUrl, trimToNull(request.getCoverUrl()))
            .set(Post::getStatus, status)
            .set(Post::getPublishedAt, publishedAt)
            .set(Post::getReadingMinutes, calculateReadingMinutes(request.getContentMd()))
            .set(Post::getUpdatedAt, now));

    replaceTags(id, request.getTags());
    return detail(id);
  }

  /** 发布：置 published 并写入发布时间（已有发布时间则保留）。 */
  @Override
  @Transactional
  public PostAdminDetail publish(long id) {
    Post existing = requirePost(id);
    OffsetDateTime publishedAt =
        existing.getPublishedAt() == null ? OffsetDateTime.now() : existing.getPublishedAt();
    postMapper.update(
        null,
        new LambdaUpdateWrapper<Post>()
            .eq(Post::getId, id)
            .set(Post::getStatus, STATUS_PUBLISHED)
            .set(Post::getPublishedAt, publishedAt)
            .set(Post::getUpdatedAt, OffsetDateTime.now()));
    return detail(id);
  }

  /** 下线：置 draft 并清空发布时间，前台列表与足迹点随即不再返回该文章。 */
  @Override
  @Transactional
  public PostAdminDetail unpublish(long id) {
    requirePost(id);
    postMapper.update(
        null,
        new LambdaUpdateWrapper<Post>()
            .eq(Post::getId, id)
            .set(Post::getStatus, STATUS_DRAFT)
            .set(Post::getPublishedAt, null)
            .set(Post::getUpdatedAt, OffsetDateTime.now()));
    return detail(id);
  }

  /** 删除文章：post_tags 与 post_locations 由数据库外键级联清理。 */
  @Override
  @Transactional
  public void delete(long id) {
    requirePost(id);
    postMapper.deleteById(id);
  }

  /** 设置足迹点：存在则更新，不存在则插入；geom 由数据库触发器依据经纬度生成。 */
  @Override
  @Transactional
  public LocationView upsertLocation(long id, LocationSaveRequest request) {
    requirePost(id);
    String placeName = request.getPlaceName().trim();
    PostLocation existing = postLocationMapper.selectById(id);
    if (existing == null) {
      PostLocation location = new PostLocation();
      location.setPostId(id);
      location.setPlaceName(placeName);
      location.setLng(request.getLng());
      location.setLat(request.getLat());
      postLocationMapper.insert(location);
    } else {
      // 显式 set 经纬度，触发器在 UPDATE 时重新计算 geom
      postLocationMapper.update(
          null,
          new LambdaUpdateWrapper<PostLocation>()
              .eq(PostLocation::getPostId, id)
              .set(PostLocation::getPlaceName, placeName)
              .set(PostLocation::getLng, request.getLng())
              .set(PostLocation::getLat, request.getLat()));
    }
    LocationView view = new LocationView();
    view.setPostId(id);
    view.setPlaceName(placeName);
    view.setLng(request.getLng());
    view.setLat(request.getLat());
    return view;
  }

  /** 查询管理端文章详情（含正文与标签名）。 */
  @Override
  @Transactional(readOnly = true)
  public PostAdminDetail detail(long id) {
    Post post = requirePost(id);
    PostAdminDetail detail = new PostAdminDetail();
    // 先拷贝列表公共字段，再补正文与标签
    detail.setId(post.getId());
    detail.setSlug(post.getSlug());
    detail.setTitle(post.getTitle());
    detail.setSummary(post.getSummary());
    detail.setStatus(post.getStatus());
    detail.setPublishedAt(post.getPublishedAt());
    detail.setReadingMinutes(post.getReadingMinutes());
    detail.setViewCount(post.getViewCount());
    detail.setUpdatedAt(post.getUpdatedAt());
    detail.setContentMd(post.getContentMd());
    detail.setCoverUrl(post.getCoverUrl());
    detail.setCreatedAt(post.getCreatedAt());
    detail.setTags(loadTagNames(id));
    return detail;
  }

  /** 读取文章当前标签名，按名称排序保证响应稳定。 */
  private List<String> loadTagNames(long postId) {
    List<PostTag> links =
        postTagMapper.selectList(new LambdaQueryWrapper<PostTag>().eq(PostTag::getPostId, postId));
    if (links.isEmpty()) {
      return List.of();
    }
    List<Long> tagIds = links.stream().map(PostTag::getTagId).toList();
    List<Tag> tags = new ArrayList<>(tagMapper.selectBatchIds(tagIds));
    tags.sort(Comparator.comparing(Tag::getName));
    return tags.stream().map(Tag::getName).toList();
  }

  /** 按标签名 upsert 标签，并整体重建该文章的 post_tags 关联。 */
  private void replaceTags(long postId, List<String> tagNames) {
    // 先清空旧关联，再按去重后的名称重建，保持与入参完全一致
    postTagMapper.delete(new LambdaQueryWrapper<PostTag>().eq(PostTag::getPostId, postId));
    if (tagNames == null || tagNames.isEmpty()) {
      return;
    }
    Set<String> distinct = new LinkedHashSet<>();
    for (String raw : tagNames) {
      String name = raw == null ? "" : raw.trim();
      if (!name.isEmpty()) {
        distinct.add(name);
      }
    }
    for (String name : distinct) {
      Tag tag = ensureTag(name);
      PostTag link = new PostTag();
      link.setPostId(postId);
      link.setTagId(tag.getId());
      postTagMapper.insert(link);
    }
  }

  /** 按名取标签，不存在则创建；slug 冲突时追加序号，避免在事务内吞掉唯一键异常。 */
  private Tag ensureTag(String name) {
    if (name.length() > 40) {
      throw new BizException(ErrorCode.VALIDATION, "标签名长度不能超过 40：" + name);
    }
    Tag existing = tagMapper.selectOne(new LambdaQueryWrapper<Tag>().eq(Tag::getName, name));
    if (existing != null) {
      return existing;
    }
    String baseSlug = buildTagSlug(name);
    String slug = baseSlug;
    int sequence = 2;
    // 同名标签已在上方返回，这里只需解决不同名却生成相同 slug 的情况
    while (tagMapper.selectCount(new LambdaQueryWrapper<Tag>().eq(Tag::getSlug, slug)) > 0) {
      String suffix = "-" + sequence++;
      slug =
          baseSlug.length() + suffix.length() > 60
              ? baseSlug.substring(0, 60 - suffix.length()) + suffix
              : baseSlug + suffix;
    }
    Tag tag = new Tag();
    tag.setName(name);
    tag.setSlug(slug);
    tagMapper.insert(tag);
    return tag;
  }

  /** 由标签名推导 slug：转小写并把非字母数字折叠为短横线，中文名回退为名称哈希。 */
  private static String buildTagSlug(String name) {
    String normalized =
        name.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9]+", "-").replaceAll("(^-+)|(-+$)", "");
    if (normalized.isEmpty()) {
      return "tag-" + shortHash(name);
    }
    return normalized.length() > 60 ? normalized.substring(0, 60) : normalized;
  }

  /** 取名称 SHA-256 前 8 位十六进制，作为纯非 ASCII 标签的稳定 slug 后缀。 */
  private static String shortHash(String text) {
    try {
      MessageDigest digest = MessageDigest.getInstance("SHA-256");
      byte[] hash = digest.digest(text.getBytes(StandardCharsets.UTF_8));
      return HexFormat.of().formatHex(hash).substring(0, 8);
    } catch (NoSuchAlgorithmException exception) {
      // SHA-256 是 JDK 必备算法，正常不会走到这里
      throw new IllegalStateException("SHA-256 不可用", exception);
    }
  }

  /** 校验状态取值，只允许 draft 与 published。 */
  private static void requireValidStatus(String status) {
    if (!STATUS_DRAFT.equals(status) && !STATUS_PUBLISHED.equals(status)) {
      throw new BizException(ErrorCode.VALIDATION, "status 只能为 draft 或 published");
    }
  }

  /** 校验 slug 唯一性，excludeId 用于更新时排除自身。 */
  private void ensureSlugAvailable(String slug, Long excludeId) {
    LambdaQueryWrapper<Post> wrapper = new LambdaQueryWrapper<Post>().eq(Post::getSlug, slug);
    if (excludeId != null) {
      wrapper.ne(Post::getId, excludeId);
    }
    if (postMapper.selectCount(wrapper) > 0) {
      throw new BizException(ErrorCode.CONFLICT, "slug 已被占用：" + slug);
    }
  }

  /** 按主键取文章，不存在返回 40401。 */
  private Post requirePost(long id) {
    Post post = postMapper.selectById(id);
    if (post == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "文章不存在");
    }
    return post;
  }

  /** 阅读时长：按码点计数字符，400 字≈1 分钟，不足 1 分钟按 1 分钟。 */
  static int calculateReadingMinutes(String content) {
    if (content == null || content.isEmpty()) {
      return 1;
    }
    int characters = content.codePointCount(0, content.length());
    return Math.max(1, (int) Math.ceil(characters / (double) CHARS_PER_MINUTE));
  }

  /** 实体转列表项视图。 */
  private static PostAdminItem toItem(Post post) {
    PostAdminItem item = new PostAdminItem();
    item.setId(post.getId());
    item.setSlug(post.getSlug());
    item.setTitle(post.getTitle());
    item.setSummary(post.getSummary());
    item.setStatus(post.getStatus());
    item.setPublishedAt(post.getPublishedAt());
    item.setReadingMinutes(post.getReadingMinutes());
    item.setViewCount(post.getViewCount());
    item.setUpdatedAt(post.getUpdatedAt());
    return item;
  }

  /** 去首尾空白，空白串归一为 null，便于 MyBatis-Plus 的 null 判断。 */
  private static String trimToNull(String value) {
    if (value == null) {
      return null;
    }
    String trimmed = value.trim();
    return trimmed.isEmpty() ? null : trimmed;
  }
}
