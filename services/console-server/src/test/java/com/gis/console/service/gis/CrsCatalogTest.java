package com.gis.console.service.gis;

import static org.assertj.core.api.Assertions.assertThat;

import com.gis.console.entity.gis.vo.CrsOptionView;
import java.util.List;
import java.util.Set;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;

class CrsCatalogTest {

  @Test
  void containsUniqueSridsAndAccurateCoreDefinitions() {
    List<CrsOptionView> all = CrsCatalog.listAll();
    Set<Integer> uniqueSrids = all.stream().map(CrsOptionView::srid).collect(Collectors.toSet());
    assertThat(uniqueSrids).hasSize(all.size());
    assertThat(all.size()).isEqualTo(4 + 1 + 21 + 21 + 22 + 11 + 2);

    assertThat(CrsCatalog.resolveDisplayName(4326)).isEqualTo("WGS 84 地理坐标系 (EPSG:4326)");
    assertThat(CrsCatalog.resolveDisplayName(3857)).isEqualTo("WGS 84 / Web 墨卡托投影 (EPSG:3857)");
    assertThat(CrsCatalog.resolveDisplayName(4490)).isEqualTo("CGCS2000 国家大地坐标系 (EPSG:4490)");
    assertThat(CrsCatalog.resolveDisplayName(4547))
        .contains("CGCS2000")
        .contains("114°E")
        .contains("无带号")
        .contains("EPSG:4547");
    assertThat(CrsCatalog.resolveDisplayName(4526))
        .contains("第38带")
        .contains("含带号")
        .contains("114°E")
        .contains("EPSG:4526");
    assertThat(CrsCatalog.resolveDisplayName(32650)).isEqualTo("WGS 84 / UTM 50N 投影 (EPSG:32650)");
    assertThat(CrsCatalog.resolveDisplayName(99999)).isEqualTo("EPSG:99999");
    assertThat(CrsCatalog.resolveDisplayName(null)).isNull();
    assertThat(CrsCatalog.resolveShortLabel(4490)).isEqualTo("CGCS2000 EPSG:4490");
    assertThat(CrsCatalog.resolveShortLabel(99999)).isEqualTo("EPSG:99999");
  }

  @Test
  void supportsKeywordTypeAndGroupFiltering() {
    List<CrsOptionView> byCity = CrsCatalog.search("武汉", null, null);
    assertThat(byCity).extracting(CrsOptionView::srid).contains(4547, 4526);

    List<CrsOptionView> byCode = CrsCatalog.search("4490", null, null);
    assertThat(byCode).extracting(CrsOptionView::srid).containsExactly(4490);

    List<CrsOptionView> geographic = CrsCatalog.search(null, "geographic", null);
    assertThat(geographic).allMatch(item -> "geographic".equals(item.type()));
    assertThat(geographic).extracting(CrsOptionView::srid).contains(4326, 4490, 4610, 4214);

    List<CrsOptionView> utm = CrsCatalog.search(null, null, "utm_wgs84_north");
    assertThat(utm).hasSize(11);
    assertThat(utm).extracting(CrsOptionView::srid).contains(32643, 32650, 32653);
  }
}
