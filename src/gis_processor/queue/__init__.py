"""队列消费后端：RabbitMQ Quorum 队列与企业级降级用的 PostgreSQL 轮询。"""

from gis_processor.queue.base import Consumer

__all__ = ["Consumer"]
