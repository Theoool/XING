"""D1/D2 图 handler 的聚合导入；decorator 在这里完成注册。"""

from xing.worker import graph_deepener as _graph_deepener  # noqa: F401
from xing.worker import graph_expander as _graph_expander  # noqa: F401

__all__: list[str] = []
