package com.onion.codelab;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.http.MediaType.APPLICATION_JSON;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.jayway.jsonpath.JsonPath;
import com.onion.codelab.common.TraceIdFilter;
import com.onion.codelab.entity.admin.Post;
import com.onion.codelab.entity.auth.User;
import com.onion.codelab.mapper.admin.PostMapper;
import com.onion.codelab.mapper.auth.UserMapper;
import jakarta.servlet.Filter;
import java.nio.charset.StandardCharsets;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.context.WebApplicationContext;

/**
 * 管理端文章链路集成测试：草稿 → 发布 → 前台可见 → 下线 → 前台不可见。
 *
 * <p>同时覆盖 slug 冲突 40901 与足迹点写入后在前台 /locations 可见（geom 由触发器生成）。
 */
@SpringBootTest
@Transactional
@Import(TraceIdFilter.class)
class AdminPostLifecycleIntegrationTest {

  private static final String AUTH = "Authorization";

  @Autowired private WebApplicationContext webApplicationContext;
  @Autowired private UserMapper userMapper;
  @Autowired private PostMapper postMapper;
  @Autowired private PasswordEncoder passwordEncoder;

  @Autowired
  @Qualifier("springSecurityFilterChain")
  private Filter springSecurityFilterChain;

  private MockMvc mockMvc;
  private String suffix;
  private String token;

  @BeforeEach
  void setUp() throws Exception {
    mockMvc =
        MockMvcBuilders.webAppContextSetup(webApplicationContext)
            .addFilters(new TraceIdFilter(), springSecurityFilterChain)
            .build();
    suffix = UUID.randomUUID().toString().replace("-", "").substring(0, 10);

    String username = "editor-" + suffix;
    String password = "secret-" + suffix;
    User user = new User();
    user.setUsername(username);
    user.setPasswordHash(passwordEncoder.encode(password));
    userMapper.insert(user);
    token = login(username, password);
  }

  @Test
  void draftPublishUnpublishDrivesPublicVisibility() throws Exception {
    String slug = "lifecycle-" + suffix;
    String title = "title-" + suffix;
    // 1000 个字符按 400 字/分钟计算得到 3 分钟
    String content = "字".repeat(1000);
    String body = postBody(slug, title, content);

    String created =
        mockMvc
            .perform(
                post("/api/v1/admin/posts")
                    .header(AUTH, bearer(token))
                    .contentType(APPLICATION_JSON)
                    .content(body.getBytes(StandardCharsets.UTF_8)))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.code").value(0))
            .andExpect(jsonPath("$.data.status").value("draft"))
            .andExpect(jsonPath("$.data.readingMinutes").value(3))
            .andExpect(jsonPath("$.data.tags.length()").value(2))
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);
    long id = ((Number) JsonPath.parse(created).read("$.data.id")).longValue();

    // 草稿不得出现在公开列表
    assertThat(publicTotal(title)).isZero();

    // 发布后 published_at 非空，前台可见
    mockMvc
        .perform(patch("/api/v1/admin/posts/" + id + "/publish").header(AUTH, bearer(token)))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.data.status").value("published"))
        .andExpect(jsonPath("$.data.publishedAt").isNotEmpty());

    Map<String, Object> data = publicList(title);
    assertThat(((Number) data.get("total")).longValue()).isEqualTo(1L);
    List<?> items = (List<?>) data.get("list");
    assertThat(((Map<?, ?>) items.get(0)).get("slug")).isEqualTo(slug);

    // 下线后 published_at 清空，前台不可见
    mockMvc
        .perform(patch("/api/v1/admin/posts/" + id + "/unpublish").header(AUTH, bearer(token)))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.data.status").value("draft"));
    assertThat(publicTotal(title)).isZero();

    Post stored = postMapper.selectById(id);
    assertThat(stored.getPublishedAt()).isNull();
    assertThat(stored.getReadingMinutes()).isEqualTo(3);
  }

  @Test
  void duplicateSlugIsRejectedWithConflict() throws Exception {
    String slug = "duplicate-" + suffix;
    insertPost(slug, "existing-" + suffix, "published");

    mockMvc
        .perform(
            post("/api/v1/admin/posts")
                .header(AUTH, bearer(token))
                .contentType(APPLICATION_JSON)
                .content(postBody(slug, "dup-" + suffix, "正文").getBytes(StandardCharsets.UTF_8)))
        .andExpect(status().isConflict())
        .andExpect(jsonPath("$.code").value(40901));
  }

  @Test
  void locationUpsertIsVisibleToPublicLocations() throws Exception {
    String slug = "geo-" + suffix;
    Post post = insertPost(slug, "geo-title-" + suffix, "published");

    mockMvc
        .perform(
            put("/api/v1/admin/posts/" + post.getId() + "/location")
                .header(AUTH, bearer(token))
                .contentType(APPLICATION_JSON)
                .content(
                    ("{\"placeName\":\"杭州西湖-" + suffix + "\",\"lng\":120.15,\"lat\":30.28}")
                        .getBytes(StandardCharsets.UTF_8)))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.data.placeName").value("杭州西湖-" + suffix));

    String body =
        mockMvc
            .perform(get("/api/v1/locations?bbox=120.0,30.0,120.3,30.5"))
            .andExpect(status().isOk())
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);
    List<Map<String, Object>> list = JsonPath.parse(body).read("$.data");
    Map<String, Object> hit =
        list.stream()
            .filter(item -> slug.equals(item.get("slug")))
            .findFirst()
            .orElseThrow(() -> new AssertionError("足迹点未出现在公开接口"));
    assertThat(hit.get("placeName")).isEqualTo("杭州西湖-" + suffix);
    // 触发器依据经纬度写入了 geography，bbox 空间过滤才能命中
    assertThat(((Number) hit.get("lng")).doubleValue()).isEqualTo(120.15);
  }

  // ---------- 辅助方法 ----------

  /** 登录并取回 Bearer 令牌，IP 取随机值避免触发限流。 */
  private String login(String username, String password) throws Exception {
    String body = "{\"username\":\"" + username + "\",\"password\":\"" + password + "\"}";
    String response =
        mockMvc
            .perform(
                post("/api/v1/auth/login")
                    .with(request -> {
                      request.setRemoteAddr("172.20." + (int) (Math.random() * 200) + ".7");
                      return request;
                    })
                    .contentType(APPLICATION_JSON)
                    .content(body.getBytes(StandardCharsets.UTF_8)))
            .andExpect(status().isOk())
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);
    return JsonPath.parse(response).read("$.data.accessToken");
  }

  private static String bearer(String token) {
    return "Bearer " + token;
  }

  /** 文章写入 JSON：带两个标签，正文由调用方决定。 */
  private static String postBody(String slug, String title, String content) {
    return "{\"slug\":\""
        + slug
        + "\",\"title\":\""
        + title
        + "\",\"summary\":\"摘要-"
        + slug
        + "\",\"contentMd\":\""
        + content
        + "\",\"tags\":[\"GIS-"
        + slug
        + "\",\"笔记-"
        + slug
        + "\"]}";
  }

  /** 公开列表按标题关键词检索，读取 data 对象。 */
  private Map<String, Object> publicList(String keyword) throws Exception {
    String body =
        mockMvc
            .perform(get("/api/v1/posts").param("q", keyword).param("size", "50"))
            .andExpect(status().isOk())
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);
    return JsonPath.parse(body).read("$.data");
  }

  private long publicTotal(String keyword) throws Exception {
    return ((Number) publicList(keyword).get("total")).longValue();
  }

  /** 直接落库一篇已发布文章，作为管理接口的测试前置数据。 */
  private Post insertPost(String slug, String title, String status) {
    Post post = new Post();
    post.setSlug(slug);
    post.setTitle(title);
    post.setSummary("摘要-" + slug);
    post.setContentMd("正文-" + slug);
    post.setStatus(status);
    post.setPublishedAt("published".equals(status) ? OffsetDateTime.now() : null);
    post.setViewCount(0L);
    post.setReadingMinutes(1);
    post.setUpdatedAt(OffsetDateTime.now());
    postMapper.insert(post);
    return post;
  }
}
