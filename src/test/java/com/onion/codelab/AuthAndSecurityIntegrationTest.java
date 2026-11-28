package com.onion.codelab;

import static org.springframework.http.MediaType.APPLICATION_JSON;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.jayway.jsonpath.JsonPath;
import com.onion.codelab.common.TraceIdFilter;
import com.onion.codelab.entity.auth.User;
import com.onion.codelab.mapper.auth.UserMapper;
import com.onion.codelab.security.JwtService;
import jakarta.servlet.Filter;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import org.assertj.core.api.Assertions;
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
 * 鉴权与安全集成测试：真实库 + 事务回滚。
 *
 * <p>覆盖登录成功/失败、同 IP 失败限流、以及未认证访问管理接口时的统一 401 响应。 限流桶状态不随事务回滚，因此每个用例使用独立 IP。
 */
@SpringBootTest
@Transactional
@Import(TraceIdFilter.class)
class AuthAndSecurityIntegrationTest {

  @Autowired private WebApplicationContext webApplicationContext;
  @Autowired private UserMapper userMapper;
  @Autowired private PasswordEncoder passwordEncoder;
  @Autowired private JwtService jwtService;

  @Autowired
  @Qualifier("springSecurityFilterChain")
  private Filter springSecurityFilterChain;

  private MockMvc mockMvc;
  private String suffix;
  private String username;
  private String password;
  private String clientIp;

  @BeforeEach
  void setUp() {
    // MockMvc 手动挂载链路标识过滤器与安全链，避免依赖 @AutoConfigureMockMvc 的包路径
    mockMvc =
        MockMvcBuilders.webAppContextSetup(webApplicationContext)
            .addFilters(new TraceIdFilter(), springSecurityFilterChain)
            .build();
    suffix = UUID.randomUUID().toString().replace("-", "").substring(0, 10);
    username = "auth-" + suffix;
    password = "secret-" + suffix;
    // 每个用例独立 IP，避免共享内存令牌桶互相干扰
    clientIp = "10." + (int) (Math.random() * 200) + "." + (int) (Math.random() * 200) + ".9";

    User user = new User();
    user.setUsername(username);
    user.setPasswordHash(passwordEncoder.encode(password));
    userMapper.insert(user);
  }

  @Test
  void loginReturnsTokenAndMeReportsUsername() throws Exception {
    String body = loginBody(username, password);
    String response =
        mockMvc
            .perform(
                post("/api/v1/auth/login")
                    .with(request -> {
                      request.setRemoteAddr(clientIp);
                      return request;
                    })
                    .contentType(APPLICATION_JSON)
                    .content(body.getBytes(StandardCharsets.UTF_8)))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.code").value(0))
            .andExpect(jsonPath("$.data.accessToken").isNotEmpty())
            .andExpect(jsonPath("$.data.expiresIn").value(7200))
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);

    String token = JsonPath.parse(response).read("$.data.accessToken");

    mockMvc
        .perform(get("/api/v1/auth/me").header("Authorization", "Bearer " + token))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.data.username").value(username));

    // 签发与解析应保持一致
    Assertions.assertThat(jwtService.parseUsername(token)).contains(username);
  }

  @Test
  void loginWithWrongPasswordReturnsUnauthorized() throws Exception {
    mockMvc
        .perform(
            post("/api/v1/auth/login")
                .with(request -> {
                  request.setRemoteAddr(clientIp);
                  return request;
                })
                .contentType(APPLICATION_JSON)
                .content(loginBody(username, "wrong-password").getBytes(StandardCharsets.UTF_8)))
        .andExpect(status().isUnauthorized())
        .andExpect(jsonPath("$.code").value(40101))
        .andExpect(jsonPath("$.data").isEmpty());
  }

  @Test
  void loginIsLimitedToFiveFailuresPerMinute() throws Exception {
    // 连续 5 次失败仍返回 401，第 6 次被限流为 429
    for (int i = 0; i < 5; i++) {
      mockMvc
          .perform(
              post("/api/v1/auth/login")
                  .with(request -> {
                    request.setRemoteAddr(clientIp);
                    return request;
                  })
                  .contentType(APPLICATION_JSON)
                  .content(loginBody(username, "bad-" + i).getBytes(StandardCharsets.UTF_8)))
          .andExpect(status().isUnauthorized())
          .andExpect(jsonPath("$.code").value(40101));
    }

    mockMvc
        .perform(
            post("/api/v1/auth/login")
                .with(request -> {
                  request.setRemoteAddr(clientIp);
                  return request;
                })
                .contentType(APPLICATION_JSON)
                .content(loginBody(username, password).getBytes(StandardCharsets.UTF_8)))
        .andExpect(status().isTooManyRequests())
        .andExpect(jsonPath("$.code").value(42901));
  }

  @Test
  void adminEndpointWithoutTokenReturnsUnifiedUnauthorized() throws Exception {
    mockMvc
        .perform(get("/api/v1/admin/posts"))
        .andExpect(status().isUnauthorized())
        .andExpect(jsonPath("$.code").value(40101))
        .andExpect(jsonPath("$.message").value("未认证"))
        .andExpect(jsonPath("$.data").isEmpty())
        .andExpect(jsonPath("$.traceId").isNotEmpty());
  }

  /** 拼装登录 JSON，避免在测试中引入序列化依赖。 */
  private static String loginBody(String username, String password) {
    return "{\"username\":\"" + username + "\",\"password\":\"" + password + "\"}";
  }
}
