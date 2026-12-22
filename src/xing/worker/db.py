"""兼容转发。实现已移到 ``xing.db.worker``（Agent Runtime 与 worker 共用）。

新代码请直接从 ``xing.db.worker`` 导入。
"""

from xing.db.worker import (
    WorkerSession,
    dispose,
    privileged_worker_session,
    worker_engine,
)

__all__ = [
    "WorkerSession",
    "dispose",
    "privileged_worker_session",
    "worker_engine",
]
