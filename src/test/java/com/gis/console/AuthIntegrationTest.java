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
import java.security.MessageDigest;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.AfterEach;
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

/** 鉴权与防爆破集成测试（真实数据库 + Redis + 事务回滚）。 */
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

  @AfterEach
  void tearDown() {
    stringRedisTemplate.delete(
        List.of(
            "gis:rate:challenge:" + clientIp,
            "gis:rate:login:ip:" + clientIp,
            "gis:rate:login:user:fail:" + username,
            "gis:rate:login:user:lock:" + username));
  }

  @Test
  void challengeEndpointIsPublicAndReturnsPowParameters() throws Exception {
    String response =
        mockMvc
            .perform(
                post("/api/v1/auth/challenge")
                    .with(req -> {
                      req.setRemoteAddr(clientIp);
                      return req;
                    })
                    .contentType(APPLICATION_JSON)
                    .content(
                        ("{\"username\":\"" + username + "\"}").getBytes(StandardCharsets.UTF_8)))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.code").value(0))
            .andExpect(jsonPath("$.data.challengeId").isNotEmpty())
            .andExpect(jsonPath("$.data.salt").isNotEmpty())
            .andExpect(jsonPath("$.data.algorithm").value("SHA-256"))
            .andExpect(jsonPath("$.data.expiresIn").value(180))
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);

    String challengeId = JsonPath.parse(response).read("$.data.challengeId");
    assertThat(stringRedisTemplate.opsForValue().get("gis:auth:challenge:" + challengeId))
        .isNotBlank();
    stringRedisTemplate.delete("gis:auth:challenge:" + challengeId);
  }

  @Test
  void wrongNonceReturns40001AndConsumesChallenge() throws Exception {
    ChallengeData challenge = requestChallenge(clientIp, username);
    mockMvc
        .perform(
            post("/api/v1/auth/login")
                .with(req -> {
                  req.setRemoteAddr(clientIp);
                  return req;
                })
                .contentType(APPLICATION_JSON)
                .content(
                    loginBody(username, password, challenge.challengeId(), "invalid")
                        .getBytes(StandardCharsets.UTF_8)))
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.code").value(40001));
    assertThat(
            stringRedisTemplate.opsForValue().get("gis:auth:challenge:" + challenge.challengeId()))
        .isNull();
  }

  @Test
  void loginReturnsTokenAndMeReportsUser() throws Exception {
    ChallengeData challenge = requestChallenge(clientIp, username);
    String nonce = solvePow(challenge.salt(), challenge.difficulty());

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
                        loginBody(username, password, challenge.challengeId(), nonce)
                            .getBytes(StandardCharsets.UTF_8)))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.code").value(0))
            .andExpect(jsonPath("$.data.accessToken").isNotEmpty())
            .andExpect(jsonPath("$.data.expiresIn").value(7200))
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);

    assertThat(
            stringRedisTemplate.opsForValue().get("gis:auth:challenge:" + challenge.challengeId()))
        .isNull();

    String token = JsonPath.parse(response).read("$.data.accessToken");
    mockMvc
        .perform(get("/api/v1/auth/me").header("Authorization", "Bearer " + token))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.data.username").value(username))
        .andExpect(jsonPath("$.data.role").value("ADMIN"));
  }

  @Test
  void fiveWrongPasswordsLockAccountEvenFromDifferentIp() throws Exception {
    for (int i = 0; i < 5; i++) {
      ChallengeData challenge = requestChallenge(clientIp, username);
      String nonce = solvePow(challenge.salt(), challenge.difficulty());
      mockMvc
          .perform(
              post("/api/v1/auth/login")
                  .with(req -> {
                    req.setRemoteAddr(clientIp);
                    return req;
                  })
                  .contentType(APPLICATION_JSON)
                  .content(
                      loginBody(username, "bad-" + i, challenge.challengeId(), nonce)
                          .getBytes(StandardCharsets.UTF_8)))
          .andExpect(status().isUnauthorized())
          .andExpect(jsonPath("$.code").value(40101));
    }

    String anotherIp = "10.250.250.9";
    ChallengeData anotherChallenge = requestChallenge(anotherIp, username);
    String anotherNonce = solvePow(anotherChallenge.salt(), anotherChallenge.difficulty());
    mockMvc
        .perform(
            post("/api/v1/auth/login")
                .with(req -> {
                  req.setRemoteAddr(anotherIp);
                  return req;
                })
                .contentType(APPLICATION_JSON)
                .content(
                    loginBody(username, password, anotherChallenge.challengeId(), anotherNonce)
                        .getBytes(StandardCharsets.UTF_8)))
        .andExpect(status().isTooManyRequests())
        .andExpect(jsonPath("$.code").value(42901));

    stringRedisTemplate.delete(
        List.of(
            "gis:auth:challenge:" + anotherChallenge.challengeId(),
            "gis:rate:challenge:" + anotherIp,
            "gis:rate:login:ip:" + anotherIp));
  }

  private ChallengeData requestChallenge(String ip, String user) throws Exception {
    String response =
        mockMvc
            .perform(
                post("/api/v1/auth/challenge")
                    .with(req -> {
                      req.setRemoteAddr(ip);
                      return req;
                    })
                    .contentType(APPLICATION_JSON)
                    .content(("{\"username\":\"" + user + "\"}").getBytes(StandardCharsets.UTF_8)))
            .andExpect(status().isOk())
            .andReturn()
            .getResponse()
            .getContentAsString(StandardCharsets.UTF_8);
    String challengeId = JsonPath.parse(response).read("$.data.challengeId");
    String salt = JsonPath.parse(response).read("$.data.salt");
    int difficulty = JsonPath.parse(response).read("$.data.difficulty");
    return new ChallengeData(challengeId, salt, difficulty);
  }

  private static String solvePow(String salt, int difficulty) throws Exception {
    MessageDigest md = MessageDigest.getInstance("SHA-256");
    for (long n = 0; n < 50_000_000L; n++) {
      String nonce = Long.toString(n);
      md.reset();
      byte[] digest = md.digest((salt + ":" + nonce).getBytes(StandardCharsets.UTF_8));
      if (hasLeadingZeroBits(digest, difficulty)) {
        return nonce;
      }
    }
    throw new IllegalStateException("未能求得有效 PoW nonce");
  }

  private static boolean hasLeadingZeroBits(byte[] digest, int bits) {
    int fullBytes = bits / 8;
    int remainderBits = bits % 8;
    for (int i = 0; i < fullBytes; i++) {
      if (digest[i] != 0) {
        return false;
      }
    }
    if (remainderBits == 0) {
      return true;
    }
    int mask = (0xFF << (8 - remainderBits)) & 0xFF;
    return (digest[fullBytes] & mask) == 0;
  }

  private static String loginBody(
      String username, String password, String challengeId, String nonce) {
    return "{\"username\":\""
        + username
        + "\",\"password\":\""
        + password
        + "\",\"challengeId\":\""
        + challengeId
        + "\",\"nonce\":\""
        + nonce
        + "\"}";
  }

  private record ChallengeData(String challengeId, String salt, int difficulty) {}
}
