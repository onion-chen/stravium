package com.gis.console.config;

import com.gis.console.security.JwtAuthenticationFilter;
import com.gis.console.security.RestSecurityErrorWriter;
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
 * <p>公开图层目录、探针、登录、健康检查与 Scalar 接口文档放行；{@code /internal/auth/check-layer} 由控制器内部校验可信网关来源与 JWT/API
 * Key；其余管理接口必须携带有效 Bearer 令牌。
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

  /** 口令编码器：BCrypt 强度 10。 */
  @Bean
  public PasswordEncoder passwordEncoder() {
    return new BCryptPasswordEncoder(10);
  }

  /** 关闭 Boot 默认内存用户。 */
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
        .sessionManagement(
            session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
        .authorizeHttpRequests(auth ->
            auth.requestMatchers(
                    "/api/v1/ping",
                    "/api/v1/open/layers",
                    "/api/v1/open/layers/*/legend",
                    "/api/v1/open/catalog",
                    "/api/v1/auth/challenge",
                    "/api/v1/auth/login",
                    "/internal/auth/check-layer",
                    "/actuator/health",
                    "/actuator/health/**",
                    "/v3/api-docs",
                    "/v3/api-docs/**",
                    "/scalar",
                    "/scalar/**")
                .permitAll()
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
