# tests

pytest 回归集。文件平铺是刻意的：**文件名就是索引**，按前缀就能找到对应模块。

## 命名约定

| 前缀 / 形式 | 含义 | 例子 |
|---|---|---|
| `test_api_*.py` | HTTP 契约：状态码、出入参、租户隔离 | `test_api_knowledge.py` |
| `test_<module>.py` | 对应 `src/xing/<module>` 或同名 service | `test_chunker.py`、`test_editorial_control.py` |
| `test_<flow>.py` / `test_<domain>_*.py` | 跨层链路 | `test_api_flow.py`、`test_agent_pipeline.py` |
| `sql/` | 数据库级回归（RLS、权限、探针） | `tests/sql/rls_check.sql` |

## 怎么跑

**标准环境是容器**——`.env` 里的主机名是 `db` / `redis` / `minio`，宿主机直接跑会 `socket.gaierror`。

**测试只跑独立库 `xing_test`**：`./dev.sh test`（或 `make test`）每次都会
`DROP + CREATE` 测试库、跑迁移、授予 `xing_app`/`xing_worker` 权限，并把 Redis
切到 db 1；开发库 `xing` 完全不受影响。`tests/conftest.py` 有硬门禁：连接串
库名不以 `_test` 结尾时 pytest 直接报错退出。

```bash
# 全量（自动重建 xing_test）
make test
# 或
./dev.sh test

# 单文件 / 单个用例（参数透传）
./dev.sh test tests/test_api_knowledge.py -q
./dev.sh test tests/test_auth.py::test_login_succeeds_and_returns_me -q
```

不要绕过入口直接 `docker compose exec api pytest`：那会连到开发库，被 conftest
门禁拦下；测试库也不会有最新的迁移/授权。

宿主机只适合**收集**与静态检查：

```bash
.venv/Scripts/python -m pytest --collect-only -q
.venv/Scripts/python -m ruff check src tests
```

## 约定

- 一个测试只验证一个契约，失败信息要能直接指向原因；
- 需要外部 provider 的用例自己跳过（`pytest.skip`），不要让默认回归依赖网络；
- 新增测试先想清楚它属于哪一层：纯逻辑（domain）、服务（service）还是 HTTP（api），名字跟层走；
- 改完接口先跑 `pytest tests/test_api_*.py`，再用 `scripts/dev/generate_api_doc.py` 更新文档。
