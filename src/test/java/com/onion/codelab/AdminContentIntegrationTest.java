package com.onion.codelab;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.http.MediaType.APPLICATION_JSON;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.multipart;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.jayway.jsonpath.JsonPath;
import com.onion.codelab.common.TraceIdFilter;
import com.onion.codelab.entity.admin.Project;
import com.onion.codelab.entity.auth.User;
import com.onion.codelab.mapper.admin.ProjectMapper;
import com.onion.codelab.mapper.auth.UserMapper;
import jakarta.servlet.Filter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.context.WebApplicationContext;

/**
 * 管理端标签、项目与图片上传集成测试：真实库 + 事务回滚。
 *
 * <p>上传文件写入 UPLOAD_DIR（测试环境指向临时目录），用例结束即删除刚生成的文件。
 */
@SpringBootTest
@Transactional
@Import(TraceIdFilter.class)
class AdminContentIntegrationTest {

  private static final String AUTH = "Authorization";

  /** 1x1 透明 PNG，用于验证白名单通过路径。 */
  private static final byte[] PNG_BYTES =
      Base64.getDecoder()
          .decode(
              "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==");

  @Autowired private WebApplicationContext webApplicationContext;
  @Autowired private UserMapper userMapper;
  @Autowired private ProjectMapper projectMapper;
  @Autowired private PasswordEncoder passwordEncoder;

  @Autowired
  @Qualifier("springSecurityFilterChain")
  private Filter springSecurityFilterChain;

  @Value("${app.upload.dir}")
  private String uploadDir;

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

    String username = "content-" + suffix;
    String password = "secret-" + suffix;
    User user = new User();
    user.setUsername(username);
    user.setPasswordHash(passwordEncoder.encode(password));
    userMapper.insert(user);
    token = login(username, password);
  }

  @Test
  void tagCrudRejectsDuplicates() throws Exception {
    String name = "标签-" + suffix;
    String slug = "tag-" + suffix;
    String body = "{\"name\":\"" + name + "\",\"slug\":\"" + slug + "\"}";

    String created =
        mockMvc
            .perform(
                post("/api/v1/admin/tags")
                    .header(AUTH, bearer(token))
                    .contentType(APPLICATION_JSON)
                    .content(body.getBytes(StandardCharsets.UTF_8)))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.data.name").value(name))
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);
    long id = ((Number) JsonPath.parse(created).read("$.data.id")).longValue();

    // 同名再建返回 40901
    mockMvc
        .perform(
            post("/api/v1/admin/tags")
                .header(AUTH, bearer(token))
                .contentType(APPLICATION_JSON)
                .content(body.getBytes(StandardCharsets.UTF_8)))
        .andExpect(status().isConflict())
        .andExpect(jsonPath("$.code").value(40901));

    String renamed = "{\"name\":\"" + name + "-改\",\"slug\":\"" + slug + "-b\"}";
    mockMvc
        .perform(
            put("/api/v1/admin/tags/" + id)
                .header(AUTH, bearer(token))
                .contentType(APPLICATION_JSON)
                .content(renamed.getBytes(StandardCharsets.UTF_8)))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.data.name").value(name + "-改"));

    mockMvc
        .perform(delete("/api/v1/admin/tags/" + id).header(AUTH, bearer(token)))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.code").value(0));

    // 删除后公开标签列表中不再出现该 slug
    String publicBody =
        mockMvc
            .perform(get("/api/v1/tags"))
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);
    List<Map<String, Object>> tags = JsonPath.parse(publicBody).read("$.data");
    assertThat(tags).noneMatch(item -> (slug + "-b").equals(item.get("slug")));
  }

  @Test
  void projectCrudKeepsTechStackArray() throws Exception {
    String slug = "proj-" + suffix;
    String body =
        "{\"slug\":\""
            + slug
            + "\",\"name\":\"项目-"
            + suffix
            + "\",\"summary\":\"摘要\",\"descriptionMd\":\"# 描述\","
            + "\"techStack\":[\"Java\",\"PostGIS\"],\"sortOrder\":3,\"featured\":true}";

    String created =
        mockMvc
            .perform(
                post("/api/v1/admin/projects")
                    .header(AUTH, bearer(token))
                    .contentType(APPLICATION_JSON)
                    .content(body.getBytes(StandardCharsets.UTF_8)))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.data.techStack[0]").value("Java"))
            .andExpect(jsonPath("$.data.featured").value(true))
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);
    long id = ((Number) JsonPath.parse(created).read("$.data.id")).longValue();

    // slug 冲突
    mockMvc
        .perform(
            post("/api/v1/admin/projects")
                .header(AUTH, bearer(token))
                .contentType(APPLICATION_JSON)
                .content(body.getBytes(StandardCharsets.UTF_8)))
        .andExpect(status().isConflict())
        .andExpect(jsonPath("$.code").value(40901));

    String updated = body.replace("\"featured\":true", "\"featured\":false");
    String putBody =
        mockMvc
            .perform(
                put("/api/v1/admin/projects/" + id)
                    .header(AUTH, bearer(token))
                    .contentType(APPLICATION_JSON)
                    .content(updated.getBytes(StandardCharsets.UTF_8)))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.data.featured").value(false))
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);

    // 更新后 text[] 仍按原样读回，确认数组字段没有被写坏
    Project persisted = projectMapper.selectById(id);
    assertThat(persisted.getTechStack()).as("库中 tech_stack").containsExactly("Java", "PostGIS");
    assertThat(putBody).as("PUT 响应").contains("Java");

    mockMvc
        .perform(delete("/api/v1/admin/projects/" + id).header(AUTH, bearer(token)))
        .andExpect(status().isOk());

    String publicBody =
        mockMvc
            .perform(get("/api/v1/projects"))
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);
    List<Map<String, Object>> projects = JsonPath.parse(publicBody).read("$.data");
    assertThat(projects).noneMatch(item -> slug.equals(item.get("slug")));
  }

  @Test
  void uploadAcceptsPngAndRejectsOtherMediaTypes() throws Exception {
    MockMultipartFile png = new MockMultipartFile("file", "avatar.png", "image/png", PNG_BYTES);
    String response =
        mockMvc
            .perform(multipart("/api/v1/admin/upload").file(png).header(AUTH, bearer(token)))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.code").value(0))
            .andExpect(jsonPath("$.data.url").isNotEmpty())
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);
    String url = JsonPath.parse(response).read("$.data.url");
    assertThat(url).startsWith("/uploads/").endsWith(".png");

    // 落盘校验：文件确实写入 UPLOAD_DIR
    Path stored = Path.of(uploadDir).toAbsolutePath().resolve(url.substring("/uploads/".length()));
    try {
      assertThat(stored).exists();
      assertThat(Files.readAllBytes(stored)).isEqualTo(PNG_BYTES);
    } finally {
      Files.deleteIfExists(stored);
    }

    // 非白名单类型返回 41501
    MockMultipartFile text =
        new MockMultipartFile(
            "file", "note.txt", "text/plain", "hello".getBytes(StandardCharsets.UTF_8));
    mockMvc
        .perform(multipart("/api/v1/admin/upload").file(text).header(AUTH, bearer(token)))
        .andExpect(status().isUnsupportedMediaType())
        .andExpect(jsonPath("$.code").value(41501));
  }

  /** 登录取令牌，IP 随机避免触发失败限流。 */
  private String login(String username, String password) throws Exception {
    String body = "{\"username\":\"" + username + "\",\"password\":\"" + password + "\"}";
    String response =
        mockMvc
            .perform(
                post("/api/v1/auth/login")
                    .with(request -> {
                      request.setRemoteAddr("172.21." + (int) (Math.random() * 200) + ".8");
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
}
