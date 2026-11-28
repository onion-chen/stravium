package com.onion.codelab;

import static org.assertj.core.api.Assertions.assertThat;

import com.onion.codelab.entity.admin.Post;
import com.onion.codelab.entity.admin.PostLocation;
import com.onion.codelab.mapper.admin.PostLocationMapper;
import com.onion.codelab.mapper.admin.PostMapper;
import com.onion.codelab.mapper.open.SystemMapper;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.transaction.annotation.Transactional;

@SpringBootTest
@Transactional
class SmokeIntegrationTest {

  @Autowired private SystemMapper systemMapper;
  @Autowired private PostMapper postMapper;
  @Autowired private PostLocationMapper postLocationMapper;

  @Test
  void databaseAndPostgisAreReachable() {
    assertThat(systemMapper.postgisVersion()).startsWith("3.");
  }

  @Test
  void crudAndSpatialQueryWork() {
    Post post = new Post();
    post.setSlug("smoke-" + UUID.randomUUID());
    post.setTitle("smoke");
    post.setSummary("smoke summary");
    post.setContentMd("# smoke");
    post.setStatus("draft");
    postMapper.insert(post);
    assertThat(post.getId()).isNotNull();

    PostLocation location = new PostLocation();
    location.setPostId(post.getId());
    location.setPlaceName("北京");
    location.setLng(116.4);
    location.setLat(39.9);
    postLocationMapper.insert(location);

    assertThat(systemMapper.locationWkt(post.getId())).startsWith("POINT(");
  }
}
