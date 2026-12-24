package com.gis.console.service.auth;

import com.gis.console.entity.auth.vo.LoginResponse;
import com.gis.console.entity.auth.vo.MeResponse;

/** 鉴权业务接口。 */
public interface AuthService {

  LoginResponse login(
      String username, String password, String captchaId, String captchaCode, String clientIp);

  MeResponse me(String username);
}
