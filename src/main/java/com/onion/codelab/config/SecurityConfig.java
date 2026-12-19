package com.onion.codelab.config;

import com.onion.codelab.security.JwtAuthenticationFilter;
import com.onion.codelab.security.RestSecurityErrorWriter;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configuration.EnableWebSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.core.userdetails.UserDetailsService;
import org.springframework.security.core.userdetails.UsernameNotFoundException;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.UsernamePasswordAuthenticationFilter;

/**
 * 安全配置：无状态 JWT 鉴权。
 *
 * <p>公开读接口、登录与健康检查放行，管理接口与 /auth/me 需要令牌；关闭 CSRF 与表单登录， 401/403 统一由 {@link RestSecurityErrorWriter}
 * 输出业务错误码。
 */
@Configuration
@EnableWebSecurity
public class SecurityConfig {

  private final JwtAuthenticationFilter jwtAuthenticationFilter;
  private final RestSecurityErrorWriter restSecurityErrorWriter;

  public SecurityConfig(
      JwtAuthenticationFilter jwtAuthenticationFilter,
      RestSecurityErrorWriter restSecurityErrorWriter) {
    this.jwtAuthenticationFilter = jwtAuthenticationFilter;
    this.restSecurityErrorWriter = restSecurityErrorWriter;
  }

  /** 口令编码器：docs/03-详细设计说明书.md §5.2 要求 BCrypt 强度 10。 */
  @Bean
  public PasswordEncoder passwordEncoder() {
    return new BCryptPasswordEncoder(10);
  }

  /**
   * 声明空 UserDetailsService 以关闭 Boot 默认生成的内存用户。
   *
   * <p>本项目的身份来源只有 JWT，登录走 AuthService 直接校验 users 表，不经过该接口。
   */
  @Bean
  public UserDetailsService userDetailsService() {
    return username -> {
      throw new UsernameNotFoundException("本项目不支持基于 UserDetailsService 的认证");
    };
  }

  @Bean
  public SecurityFilterChain securityFilterChain(HttpSecurity http) throws Exception {
    http.csrf(AbstractHttpConfigurer::disable)
        .formLogin(AbstractHttpConfigurer::disable)
        .httpBasic(AbstractHttpConfigurer::disable)
        .logout(AbstractHttpConfigurer::disable)
        // 无状态：不创建会话，令牌即身份
        .sessionManagement(
            session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
        .authorizeHttpRequests(auth ->
            auth
                // 公开读接口与登录、健康检查、接口文档、上传资源放行
                .requestMatchers(
                    "/api/v1/ping",
                    "/api/v1/posts/**",
                    "/api/v1/tags",
                    "/api/v1/locations",
                    "/api/v1/projects/**",
                    "/api/v1/open/gis/layers",
                    "/api/v1/auth/login",
                    "/internal/auth/check-layer",
                    "/actuator/health",
                    "/actuator/health/**",
                    "/v3/api-docs/**",
                    "/swagger-ui/**",
                    "/swagger-ui.html",
                    "/uploads/**")
                .permitAll()
                // 其余（/api/v1/admin/**、/api/v1/auth/me）必须携带有效令牌
                .anyRequest()
                .authenticated())
        .exceptionHandling(handling ->
            handling
                .authenticationEntryPoint(restSecurityErrorWriter)
                .accessDeniedHandler(restSecurityErrorWriter))
        .addFilterBefore(jwtAuthenticationFilter, UsernamePasswordAuthenticationFilter.class);
    return http.build();
  }
}
