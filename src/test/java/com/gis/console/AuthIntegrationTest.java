package com.gis.console;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.http.MediaType.APPLICATION_JSON;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.gis.console.common.TraceIdFilter;
import com.gis.console.entity.auth.User;
import com.gis.console.mapper.auth.UserMapper;
import com.jayway.jsonpath.JsonPath;
import jakarta.servlet.Filter;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.context.WebApplicationContext;

/** 鉴权与安全集成测试（真实数据库 + 事务回滚）。 */
@SpringBootTest
@Transactional
class AuthIntegrationTest {

  @Autowired private WebApplicationContext webApplicationContext;
  @Autowired private UserMapper userMapper;
  @Autowired private PasswordEncoder passwordEncoder;
  @Autowired private StringRedisTemplate stringRedisTemplate;

  @Autowired
  @Qualifier("springSecurityFilterChain")
  private Filter springSecurityFilterChain;

  private MockMvc mockMvc;
  private String username;
  private String password;
  private String clientIp;

  @BeforeEach
  void setUp() {
    mockMvc =
        MockMvcBuilders.webAppContextSetup(webApplicationContext)
            .addFilters(new TraceIdFilter(), springSecurityFilterChain)
            .build();
    String suffix = UUID.randomUUID().toString().replace("-", "").substring(0, 10);
    username = "auth-" + suffix;
    password = "secret-" + suffix;
    clientIp = "10." + (int) (Math.random() * 200) + "." + (int) (Math.random() * 200) + ".9";

    User user = new User();
    user.setUsername(username);
    user.setPasswordHash(passwordEncoder.encode(password));
    user.setRole("ADMIN");
    userMapper.insert(user);
  }

  @Test
  void captchaEndpointIsPublicAndReturnsSvgDataUrl() throws Exception {
    String response =
        mockMvc
            .perform(get("/api/v1/auth/captcha"))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.code").value(0))
            .andExpect(jsonPath("$.data.captchaId").isNotEmpty())
            .andExpect(jsonPath("$.data.expiresIn").value(300))
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);

    String captchaId = JsonPath.parse(response).read("$.data.captchaId");
    String imageDataUrl = JsonPath.parse(response).read("$.data.imageDataUrl");
    assertThat(imageDataUrl).startsWith("data:image/svg+xml;base64,");
    assertThat(stringRedisTemplate.opsForValue().get("gis:captcha:login:" + captchaId))
        .isNotBlank();
    stringRedisTemplate.delete("gis:captcha:login:" + captchaId);
  }

  @Test
  void wrongCaptchaReturns40001() throws Exception {
    String captchaId = requestCaptchaId();
    mockMvc
        .perform(
            post("/api/v1/auth/login")
                .with(req -> {
                  req.setRemoteAddr(clientIp);
                  return req;
                })
                .contentType(APPLICATION_JSON)
                .content(
                    loginBody(username, password, captchaId, "XXXX")
                        .getBytes(StandardCharsets.UTF_8)))
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.code").value(40001));
    assertThat(stringRedisTemplate.opsForValue().get("gis:captcha:login:" + captchaId)).isNull();
  }

  @Test
  void loginReturnsTokenAndMeReportsUser() throws Exception {
    String captchaId = requestCaptchaId();
    String captchaCode = stringRedisTemplate.opsForValue().get("gis:captcha:login:" + captchaId);
    assertThat(captchaCode).isNotBlank();

    String response =
        mockMvc
            .perform(
                post("/api/v1/auth/login")
                    .with(req -> {
                      req.setRemoteAddr(clientIp);
                      return req;
                    })
                    .contentType(APPLICATION_JSON)
                    .content(
                        loginBody(username, password, captchaId, captchaCode)
                            .getBytes(StandardCharsets.UTF_8)))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.code").value(0))
            .andExpect(jsonPath("$.data.accessToken").isNotEmpty())
            .andExpect(jsonPath("$.data.expiresIn").value(7200))
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);

    assertThat(stringRedisTemplate.opsForValue().get("gis:captcha:login:" + captchaId)).isNull();

    String token = JsonPath.parse(response).read("$.data.accessToken");
    mockMvc
        .perform(get("/api/v1/auth/me").header("Authorization", "Bearer " + token))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.data.username").value(username))
        .andExpect(jsonPath("$.data.role").value("ADMIN"));
  }

  @Test
  void wrongPasswordReturns40101AndSixthFailureReturns42901() throws Exception {
    for (int i = 0; i < 5; i++) {
      String captchaId = requestCaptchaId();
      String captchaCode = stringRedisTemplate.opsForValue().get("gis:captcha:login:" + captchaId);
      mockMvc
          .perform(
              post("/api/v1/auth/login")
                  .with(req -> {
                    req.setRemoteAddr(clientIp);
                    return req;
                  })
                  .contentType(APPLICATION_JSON)
                  .content(
                      loginBody(username, "bad-" + i, captchaId, captchaCode)
                          .getBytes(StandardCharsets.UTF_8)))
          .andExpect(status().isUnauthorized())
          .andExpect(jsonPath("$.code").value(40101));
    }
    String captchaId = requestCaptchaId();
    String captchaCode = stringRedisTemplate.opsForValue().get("gis:captcha:login:" + captchaId);
    mockMvc
        .perform(
            post("/api/v1/auth/login")
                .with(req -> {
                  req.setRemoteAddr(clientIp);
                  return req;
                })
                .contentType(APPLICATION_JSON)
                .content(
                    loginBody(username, password, captchaId, captchaCode)
                        .getBytes(StandardCharsets.UTF_8)))
        .andExpect(status().isTooManyRequests())
        .andExpect(jsonPath("$.code").value(42901));
    stringRedisTemplate.delete("gis:captcha:login:" + captchaId);
  }

  @Test
  void adminDatasetEndpointRequiresAuth() throws Exception {
    mockMvc
        .perform(get("/api/v1/admin/datasets"))
        .andExpect(status().isUnauthorized())
        .andExpect(jsonPath("$.code").value(40101))
        .andExpect(jsonPath("$.traceId").isNotEmpty());
  }

  private String requestCaptchaId() throws Exception {
    String response =
        mockMvc
            .perform(get("/api/v1/auth/captcha"))
            .andExpect(status().isOk())
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);
    return JsonPath.parse(response).read("$.data.captchaId");
  }

  private static String loginBody(
      String username, String password, String captchaId, String captchaCode) {
    return "{\"username\":\""
        + username
        + "\",\"password\":\""
        + password
        + "\",\"captchaId\":\""
        + captchaId
        + "\",\"captchaCode\":\""
        + captchaCode
        + "\"}";
  }
}
