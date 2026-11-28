package com.onion.codelab;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.jayway.jsonpath.JsonPath;
import com.onion.codelab.common.TraceIdFilter;
import com.onion.codelab.entity.admin.Post;
import com.onion.codelab.entity.admin.PostLocation;
import com.onion.codelab.entity.admin.PostTag;
import com.onion.codelab.entity.admin.Project;
import com.onion.codelab.entity.admin.Tag;
import com.onion.codelab.mapper.admin.PostLocationMapper;
import com.onion.codelab.mapper.admin.PostMapper;
import com.onion.codelab.mapper.admin.PostTagMapper;
import com.onion.codelab.mapper.admin.ProjectMapper;
import com.onion.codelab.mapper.admin.TagMapper;
import java.nio.charset.StandardCharsets;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.context.WebApplicationContext;

/**
 * 公开读接口集成测试：真实外部库 + 测试事务回滚。
 *
 * <p>每个用例使用随机后缀生成独立数据，断言只针对本次数据，避免受库中既有数据影响。
 */
@SpringBootTest
@Transactional
class PublicReadApiIntegrationTest {

  @Autowired private WebApplicationContext webApplicationContext;
  @Autowired private PostMapper postMapper;
  @Autowired private PostLocationMapper postLocationMapper;
  @Autowired private TagMapper tagMapper;
  @Autowired private PostTagMapper postTagMapper;
  @Autowired private ProjectMapper projectMapper;

  private MockMvc mockMvc;
  private String suffix;

  private Post publishedNewer;
  private Post publishedOlder;
  private Post draftPost;
  private Tag mainTag;
  private Tag draftOnlyTag;
  private Project featuredFirst;
  private Project featuredSecond;
  private Project plainProject;

  private String newerSlug;
  private String olderSlug;
  private String draftSlug;
  private String mainTagSlug;
  private String draftOnlyTagSlug;
  private String featuredFirstSlug;
  private String featuredSecondSlug;
  private String plainProjectSlug;
  private String newerContent;
  private String newerPlaceName;

  @BeforeEach
  void setUp() {
    mockMvc =
        MockMvcBuilders.webAppContextSetup(webApplicationContext)
            .addFilters(new TraceIdFilter())
            .build();
    suffix = UUID.randomUUID().toString().substring(0, 8);

    newerSlug = "post-newer-" + suffix;
    olderSlug = "post-older-" + suffix;
    draftSlug = "post-draft-" + suffix;
    mainTagSlug = "gis-" + suffix;
    draftOnlyTagSlug = "draft-" + suffix;
    featuredFirstSlug = "proj-first-" + suffix;
    featuredSecondSlug = "proj-second-" + suffix;
    plainProjectSlug = "proj-plain-" + suffix;
    newerContent = "# 正文 含深度关键词 deep" + suffix;
    newerPlaceName = "杭州·西湖 " + suffix;

    mainTag = insertTag("GIS " + suffix, mainTagSlug);
    draftOnlyTag = insertTag("Draft " + suffix, draftOnlyTagSlug);

    OffsetDateTime now = OffsetDateTime.now().withNano(0);
    publishedNewer =
        insertPost(
            newerSlug, "新文章 " + suffix, "摘要 " + suffix, newerContent, "published", now, 5L, 3);
    publishedOlder =
        insertPost(
            olderSlug,
            "旧文章 " + suffix,
            "摘要 " + suffix,
            "# 正文 普通内容",
            "published",
            now.minusDays(1),
            0L,
            1);
    draftPost =
        insertPost(draftSlug, "草稿 " + suffix, "草稿摘要 " + suffix, "# 草稿正文", "draft", null, 0L, 1);

    // 主标签挂两篇已发布 + 一篇草稿，用于验证计数只统计 published
    insertPostTag(publishedNewer, mainTag);
    insertPostTag(publishedOlder, mainTag);
    insertPostTag(draftPost, mainTag);
    insertPostTag(draftPost, draftOnlyTag);

    insertLocation(publishedNewer, newerPlaceName, 120.15, 30.28);
    insertLocation(publishedOlder, "北京 " + suffix, 116.40, 39.90);
    insertLocation(draftPost, "草稿地点 " + suffix, 121.47, 31.23);

    featuredFirst =
        insertProject(
            featuredFirstSlug,
            "项目一 " + suffix,
            "精选项目一 " + suffix,
            "# 描述一 " + suffix,
            1,
            true,
            new String[] {"Java", "Vue"});
    featuredSecond =
        insertProject(
            featuredSecondSlug,
            "项目二 " + suffix,
            "精选项目二 " + suffix,
            "# 描述二 " + suffix,
            2,
            true,
            new String[] {"PostGIS"});
    plainProject =
        insertProject(
            plainProjectSlug,
            "普通项目 " + suffix,
            "普通项目摘要 " + suffix,
            "# 描述三 " + suffix,
            0,
            false,
            new String[] {});
  }

  @Test
  void listReturnsOnlyPublishedOrderedByPublishedAtDesc() throws Exception {
    Map<String, Object> data = fetchMap("/api/v1/posts?tag=" + mainTagSlug);

    assertThat(((Number) data.get("total")).longValue()).isEqualTo(2L);
    assertThat(((Number) data.get("page")).intValue()).isEqualTo(1);
    assertThat(((Number) data.get("size")).intValue()).isEqualTo(10);

    List<Map<String, Object>> list = asList(data.get("list"));
    // 草稿被排除，只剩两篇已发布，且新的在前
    assertThat(list).hasSize(2);
    assertThat(list.get(0).get("slug")).isEqualTo(newerSlug);
    assertThat(list.get(1).get("slug")).isEqualTo(olderSlug);

    Map<String, Object> first = list.get(0);
    assertThat(first.get("title")).isEqualTo("新文章 " + suffix);
    assertThat(first.get("summary")).isEqualTo("摘要 " + suffix);
    assertThat(first.get("coverUrl")).isNull();
    assertThat(((Number) first.get("readingMinutes")).intValue()).isEqualTo(3);
    assertThat(((Number) first.get("viewCount")).longValue()).isEqualTo(5L);
    assertThat(first.get("locationName")).isEqualTo(newerPlaceName);
    assertThat(first.get("publishedAt")).isNotNull();
  }

  @Test
  void searchMatchesTitleAndContentButNotAbsentKeyword() throws Exception {
    // 两篇文章标题都含随机后缀，故 q=后缀 命中 2 篇
    Map<String, Object> titleHit = fetchMap("/api/v1/posts?q=" + suffix);
    assertThat(((Number) titleHit.get("total")).longValue()).isEqualTo(2L);

    // 深度关键词只出现在新文章正文中，命中 1 篇
    Map<String, Object> contentHit = fetchMap("/api/v1/posts?q=deep" + suffix);
    assertThat(((Number) contentHit.get("total")).longValue()).isEqualTo(1L);
    List<Map<String, Object>> contentList = asList(contentHit.get("list"));
    assertThat(contentList).hasSize(1);
    assertThat(contentList.get(0).get("slug")).isEqualTo(newerSlug);

    // 不存在的关键词不命中
    Map<String, Object> miss = fetchMap("/api/v1/posts?q=absent" + suffix);
    assertThat(((Number) miss.get("total")).longValue()).isZero();
    assertThat(asList(miss.get("list"))).isEmpty();
  }

  @Test
  void paginationReportsTotalAndSlicesRecords() throws Exception {
    Map<String, Object> secondPage =
        fetchMap("/api/v1/posts?tag=" + mainTagSlug + "&page=2&size=1");

    assertThat(((Number) secondPage.get("total")).longValue()).isEqualTo(2L);
    assertThat(((Number) secondPage.get("page")).intValue()).isEqualTo(2);
    assertThat(((Number) secondPage.get("size")).intValue()).isEqualTo(1);
    List<Map<String, Object>> list = asList(secondPage.get("list"));
    assertThat(list).hasSize(1);
    // 第二页拿到的是较旧的一篇
    assertThat(list.get(0).get("slug")).isEqualTo(olderSlug);

    // 超出总页数返回空列表但 total 不变
    Map<String, Object> overflow = fetchMap("/api/v1/posts?tag=" + mainTagSlug + "&page=9&size=1");
    assertThat(((Number) overflow.get("total")).longValue()).isEqualTo(2L);
    assertThat(asList(overflow.get("list"))).isEmpty();
  }

  @Test
  void detailIncrementsViewCountAndReturnsLocation() throws Exception {
    Map<String, Object> detail = fetchMap("/api/v1/posts/" + newerSlug);

    assertThat(detail.get("slug")).isEqualTo(newerSlug);
    assertThat(detail.get("contentMd")).isEqualTo(newerContent);
    assertThat(detail.get("locationName")).isEqualTo(newerPlaceName);
    assertThat(((Number) detail.get("lng")).doubleValue()).isEqualTo(120.15);
    assertThat(((Number) detail.get("lat")).doubleValue()).isEqualTo(30.28);
    // 初始 view_count=5，首次访问后返回 6
    assertThat(((Number) detail.get("viewCount")).longValue()).isEqualTo(6L);

    Map<String, Object> second = fetchMap("/api/v1/posts/" + newerSlug);
    assertThat(((Number) second.get("viewCount")).longValue()).isEqualTo(7L);
    // 库中计数同步累加，确认自增已落库
    assertThat(postMapper.selectById(publishedNewer.getId()).getViewCount()).isEqualTo(7L);
  }

  @Test
  void detailOfMissingOrDraftSlugReturnsNotFound() throws Exception {
    mockMvc
        .perform(get("/api/v1/posts/missing-" + suffix))
        .andExpect(status().isNotFound())
        .andExpect(jsonPath("$.code").value(40401))
        .andExpect(jsonPath("$.message").value("资源不存在"));

    // 草稿不可通过公开详情访问
    mockMvc
        .perform(get("/api/v1/posts/" + draftSlug))
        .andExpect(status().isNotFound())
        .andExpect(jsonPath("$.code").value(40401));
  }

  @Test
  void tagsCountPublishedPostsAndSortByCountDesc() throws Exception {
    List<Map<String, Object>> tags = fetchList("/api/v1/tags");

    Map<String, Object> main = findBy(tags, "slug", mainTagSlug);
    // 该标签挂了两篇已发布 + 一篇草稿，计数只算已发布
    assertThat(((Number) main.get("count")).longValue()).isEqualTo(2L);
    assertThat(main.get("name")).isEqualTo("GIS " + suffix);

    // 只挂在草稿上的标签计数为 0，仍应出现在结果中
    Map<String, Object> draftOnly = findBy(tags, "slug", draftOnlyTagSlug);
    assertThat(((Number) draftOnly.get("count")).longValue()).isZero();

    // 整体按 count 倒序
    for (int i = 1; i < tags.size(); i++) {
      long previous = ((Number) tags.get(i - 1).get("count")).longValue();
      long current = ((Number) tags.get(i).get("count")).longValue();
      assertThat(previous).isGreaterThanOrEqualTo(current);
    }
  }

  @Test
  void locationsReturnPublishedPointsAndFilterByBbox() throws Exception {
    List<Map<String, Object>> all = fetchList("/api/v1/locations");
    List<Object> allSlugs = all.stream().map(item -> item.get("slug")).toList();
    assertThat(allSlugs).contains(newerSlug, olderSlug).doesNotContain(draftSlug);

    Map<String, Object> hangzhou = findBy(all, "slug", newerSlug);
    assertThat(hangzhou.get("placeName")).isEqualTo(newerPlaceName);
    assertThat(((Number) hangzhou.get("lng")).doubleValue()).isEqualTo(120.15);
    assertThat(((Number) hangzhou.get("postId")).longValue()).isEqualTo(publishedNewer.getId());

    // 只框住杭州的 bbox，北京的点被过滤掉
    List<Map<String, Object>> filtered = fetchList("/api/v1/locations?bbox=120.0,30.0,120.3,30.5");
    List<Object> filteredSlugs = filtered.stream().map(item -> item.get("slug")).toList();
    assertThat(filteredSlugs).contains(newerSlug).doesNotContain(olderSlug);

    // 非法 bbox 走参数校验错误码
    mockMvc
        .perform(get("/api/v1/locations?bbox=1,2,3"))
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.code").value(40001));
  }

  @Test
  void projectsFilterByFeaturedAndOrderByFeaturedThenSortOrder() throws Exception {
    List<Map<String, Object>> featured = fetchList("/api/v1/projects?featured=true");
    assertThat(featured).allMatch(item -> Boolean.TRUE.equals(item.get("featured")));
    List<Object> featuredSlugs = featured.stream().map(item -> item.get("slug")).toList();
    assertThat(featuredSlugs)
        .contains(featuredFirstSlug, featuredSecondSlug)
        .doesNotContain(plainProjectSlug);
    // sort_order 1 的项目排在 sort_order 2 之前
    assertThat(featuredSlugs.indexOf(featuredFirstSlug))
        .isLessThan(featuredSlugs.indexOf(featuredSecondSlug));

    List<Map<String, Object>> all = fetchList("/api/v1/projects");
    List<Object> allSlugs = all.stream().map(item -> item.get("slug")).toList();
    assertThat(allSlugs).contains(featuredFirstSlug, featuredSecondSlug, plainProjectSlug);
    // 精选优先于非精选
    assertThat(allSlugs.indexOf(plainProjectSlug))
        .isGreaterThan(allSlugs.indexOf(featuredSecondSlug));
  }

  @Test
  void projectDetailReturnsDescriptionAndTechStack() throws Exception {
    Map<String, Object> detail = fetchMap("/api/v1/projects/" + featuredFirstSlug);

    assertThat(detail.get("name")).isEqualTo("项目一 " + suffix);
    assertThat(detail.get("descriptionMd")).isEqualTo("# 描述一 " + suffix);
    assertThat(detail.get("techStack")).isEqualTo(List.of("Java", "Vue"));
    assertThat(((Number) detail.get("sortOrder")).intValue()).isEqualTo(1);
    assertThat(detail.get("featured")).isEqualTo(true);

    mockMvc
        .perform(get("/api/v1/projects/missing-" + suffix))
        .andExpect(status().isNotFound())
        .andExpect(jsonPath("$.code").value(40401));
  }

  // ---------- 测试辅助方法 ----------

  /** 请求接口并断言成功响应，返回 UTF-8 解码后的响应体。 */
  private String fetchBody(String url) throws Exception {
    return mockMvc
        .perform(get(url))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.code").value(0))
        .andExpect(jsonPath("$.traceId").isNotEmpty())
        .andReturn()
        .getResponse()
        .getContentAsString(StandardCharsets.UTF_8);
  }

  /** 请求接口并读取 data 对象。 */
  private Map<String, Object> fetchMap(String url) throws Exception {
    return asMap(JsonPath.parse(fetchBody(url)).read("$.data"));
  }

  /** 请求接口并读取 data 数组。 */
  private List<Map<String, Object>> fetchList(String url) throws Exception {
    return asList(JsonPath.parse(fetchBody(url)).read("$.data"));
  }

  @SuppressWarnings("unchecked")
  private static Map<String, Object> asMap(Object value) {
    return (Map<String, Object>) value;
  }

  @SuppressWarnings("unchecked")
  private static List<Map<String, Object>> asList(Object value) {
    return (List<Map<String, Object>>) value;
  }

  /** 按字段值在结果集中查找目标元素，找不到时直接断言失败。 */
  private static Map<String, Object> findBy(
      List<Map<String, Object>> items, String field, Object expected) {
    return items.stream()
        .filter(item -> expected.equals(item.get(field)))
        .findFirst()
        .orElseThrow(() -> new AssertionError("未找到 " + field + "=" + expected + " 的记录"));
  }

  private Tag insertTag(String name, String slug) {
    Tag tag = new Tag();
    tag.setName(name);
    tag.setSlug(slug);
    tagMapper.insert(tag);
    return tag;
  }

  private Post insertPost(
      String slug,
      String title,
      String summary,
      String contentMd,
      String status,
      OffsetDateTime publishedAt,
      long viewCount,
      int readingMinutes) {
    Post post = new Post();
    post.setSlug(slug);
    post.setTitle(title);
    post.setSummary(summary);
    post.setContentMd(contentMd);
    post.setStatus(status);
    post.setPublishedAt(publishedAt);
    post.setViewCount(viewCount);
    post.setReadingMinutes(readingMinutes);
    postMapper.insert(post);
    return post;
  }

  private void insertPostTag(Post post, Tag tag) {
    PostTag link = new PostTag();
    link.setPostId(post.getId());
    link.setTagId(tag.getId());
    postTagMapper.insert(link);
  }

  private void insertLocation(Post post, String placeName, double lng, double lat) {
    PostLocation location = new PostLocation();
    location.setPostId(post.getId());
    location.setPlaceName(placeName);
    location.setLng(lng);
    location.setLat(lat);
    postLocationMapper.insert(location);
  }

  private Project insertProject(
      String slug,
      String name,
      String summary,
      String descriptionMd,
      int sortOrder,
      boolean featured,
      String[] techStack) {
    Project project = new Project();
    project.setSlug(slug);
    project.setName(name);
    project.setSummary(summary);
    project.setDescriptionMd(descriptionMd);
    project.setSortOrder(sortOrder);
    project.setFeatured(featured);
    project.setTechStack(techStack);
    projectMapper.insert(project);
    return project;
  }
}
