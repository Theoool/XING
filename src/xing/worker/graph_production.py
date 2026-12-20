"""C1 产线图 handler 的聚合导入；子模块各自注册 decorator。"""

from xing.worker import graph_authoring as _graph_authoring  # noqa: F401
from xing.worker import graph_production_core as _graph_production_core  # noqa: F401
from xing.worker import graph_rewrite as _graph_rewrite  # noqa: F401

__all__: list[str] = []
