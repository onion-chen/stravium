package com.gis.console.service.gis.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.gis.console.entity.gis.GisOutbox;
import com.gis.console.mapper.gis.GisOutboxMapper;
import java.time.OffsetDateTime;
import java.util.List;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.amqp.core.AmqpTemplate;
import org.springframework.amqp.core.MessagePostProcessor;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** Transactional Outbox 后台投递器（{@code app.queue.backend=rabbitmq}）。 */
@Component
@ConditionalOnProperty(name = "app.queue.backend", havingValue = "rabbitmq")
public class GisOutboxDispatcher {

  private static final Logger log = LoggerFactory.getLogger(GisOutboxDispatcher.class);
  private static final int BATCH_SIZE = 50;
  private static final int MAX_RETRIES = 5;

  private final GisOutboxMapper outboxMapper;
  private final AmqpTemplate amqpTemplate;

  public GisOutboxDispatcher(GisOutboxMapper outboxMapper, AmqpTemplate amqpTemplate) {
    this.outboxMapper = outboxMapper;
    this.amqpTemplate = amqpTemplate;
  }

  @Scheduled(fixedDelayString = "${app.queue.outbox-poll-ms:2000}")
  public void dispatchPending() {
    List<GisOutbox> pending =
        outboxMapper.selectList(
            new LambdaQueryWrapper<GisOutbox>()
                .eq(GisOutbox::getStatus, "pending")
                .orderByAsc(GisOutbox::getId)
                .last("LIMIT " + BATCH_SIZE));
    for (GisOutbox entry : pending) {
      try {
        MessagePostProcessor headerSetter =
            message -> {
              if (entry.getTraceId() != null && !entry.getTraceId().isBlank()) {
                message.getMessageProperties().setHeader("X-Trace-Id", entry.getTraceId());
              }
              message.getMessageProperties().setContentType("application/json");
              return message;
            };
        amqpTemplate.convertAndSend(
            entry.getQueueName(), (Object) entry.getPayloadJson(), headerSetter);
        entry.setStatus("sent");
        entry.setSentAt(OffsetDateTime.now());
        outboxMapper.updateById(entry);
      } catch (RuntimeException ex) {
        int retries = (entry.getRetryCount() == null ? 0 : entry.getRetryCount()) + 1;
        entry.setRetryCount(retries);
        if (retries >= MAX_RETRIES) {
          entry.setStatus("failed");
        }
        outboxMapper.updateById(entry);
        log.warn(
            "Outbox 投递失败 id={} queue={} retries={}",
            entry.getId(),
            entry.getQueueName(),
            retries,
            ex);
      }
    }
  }
}
