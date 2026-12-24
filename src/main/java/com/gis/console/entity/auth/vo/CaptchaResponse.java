package com.gis.console.entity.auth.vo;

/**
 * 登录图形验证码响应。
 *
 * @param captchaId 验证码唯一标识（登录提交时回传，一次性消费）
 * @param imageDataUrl Base64 编码的 SVG 图片 Data URL
 * @param expiresIn 有效期（秒）
 */
public record CaptchaResponse(String captchaId, String imageDataUrl, long expiresIn) {}
