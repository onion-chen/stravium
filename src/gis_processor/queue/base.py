"""消费者抽象基类。"""

from __future__ import annotations

from abc import ABC, abstractmethod


class Consumer(ABC):
    """任务消费者统一抽象。

    实现类在 :meth:`run` 中阻塞运行直到共享的 :class:`ShutdownController`
    收到停机请求。调用方通常为每个消费者实例分配一个独立线程。
    """

    def __init__(self, *, name: str) -> None:
        if not name or not name.strip():
            raise ValueError("consumer name 不能为空")
        self.name = name

    @abstractmethod
    def run(self) -> None:
        """启动消费循环；``run`` 返回即表示消费者已停止拉取新任务。"""
