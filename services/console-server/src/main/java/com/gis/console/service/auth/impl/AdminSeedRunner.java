package com.gis.console.service.auth.impl;

import com.gis.console.entity.auth.User;
import com.gis.console.mapper.auth.UserMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

/** 启动种子：users 表为空时按环境变量初始化首个管理员，多副本并发启动幂等安全。 */
@Component
public class AdminSeedRunner implements ApplicationRunner {

  private static final Logger log = LoggerFactory.getLogger(AdminSeedRunner.class);

  private final UserMapper userMapper;
  private final PasswordEncoder passwordEncoder;
  private final String initUsername;
  private final String initPassword;

  public AdminSeedRunner(
      UserMapper userMapper,
      PasswordEncoder passwordEncoder,
      @Value("${app.admin.init-username:}") String initUsername,
      @Value("${app.admin.init-password:}") String initPassword) {
    this.userMapper = userMapper;
    this.passwordEncoder = passwordEncoder;
    this.initUsername = initUsername;
    this.initPassword = initPassword;
  }

  @Override
  @Transactional
  public void run(ApplicationArguments args) {
    if (userMapper.selectCount(null) > 0) {
      return;
    }
    if (initUsername.isBlank() || initPassword.isBlank()) {
      log.warn("users 表为空且未提供 ADMIN_INIT_USERNAME/ADMIN_INIT_PASSWORD，跳过管理员初始化");
      return;
    }
    User user = new User();
    user.setUsername(initUsername.trim());
    user.setPasswordHash(passwordEncoder.encode(initPassword));
    user.setRole("ADMIN");
    try {
      userMapper.insert(user);
      log.info("已初始化管理员账号：{}", user.getUsername());
    } catch (DuplicateKeyException ex) {
      log.info("管理员账号已由其他实例初始化：{}", user.getUsername());
    }
  }
}
