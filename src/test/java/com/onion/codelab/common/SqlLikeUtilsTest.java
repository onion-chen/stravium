package com.onion.codelab.common;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;

class SqlLikeUtilsTest {

  @Test
  void escapesWildcardsAndBackslash() {
    assertThat(SqlLikeUtils.escape("50%_a\\b")).isEqualTo("50\\%\\_a\\\\b");
  }

  @Test
  void returnsNullWhenInputIsNull() {
    assertThat(SqlLikeUtils.escape(null)).isNull();
  }
}
