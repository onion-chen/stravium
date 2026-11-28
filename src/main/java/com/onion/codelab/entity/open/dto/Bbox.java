package com.onion.codelab.entity.open.dto;

/** 地图视野范围：由 bbox=minLng,minLat,maxLng,maxLat 解析而来。 */
public record Bbox(double minLng, double minLat, double maxLng, double maxLat) {}
