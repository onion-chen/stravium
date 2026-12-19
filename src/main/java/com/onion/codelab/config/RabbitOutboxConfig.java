package com.onion.codelab.config;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.annotation.EnableScheduling;

/** 仅在启用 RabbitMQ 队列后端时开启 Outbox 定时投递调度。 */
@Configuration
@EnableScheduling
@ConditionalOnProperty(name = "app.queue.backend", havingValue = "rabbitmq")
public class RabbitOutboxConfig {}
