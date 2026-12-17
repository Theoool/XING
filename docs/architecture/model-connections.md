# API 模型管理（BYOK）

## 目标

让用户管理自己的模型厂商、Base URL、API Key 与模型名，运行时按任务发起人选择模型，而不是所有账号共用一套 `OPENAI_API_KEY`。

## 作用域

| 作用域 | 归属 | 用途 |
|---|---|---|
| `USER` | 用户本人 | 该用户发起的写作、问答、导入与后台任务 |
| `WORKSPACE` | 工作区 | 工作区共享任务、默认 Chat、Embedding |

同一工作区的 Embedding 必须唯一：所有 `content_chunks` 的向量必须来自同一个 1024 维模型。因此 Embedding 只能选择 `WORKSPACE` 连接。

## 解析顺序

Chat：

1. `agent_runs.model_connection_id`（显式指定）
2. 发起人的默认 `USER` 连接
3. 工作区默认 `WORKSPACE` 连接
4. 平台环境变量

Embedding：

1. `workspace_model_settings.embedding_connection_id`
2. 工作区默认 `WORKSPACE` Embedding 连接
3. 平台环境变量

## 密钥安全

- 使用 AES-256-GCM 加密，密文存 `model_connections.api_key_ciphertext`；
- 主密钥来自 `MODEL_CREDENTIAL_KEY`（base64 32 字节）；
- API 只返回 `key_last4`，不返回完整 Key；
- 测试连接与运行日志不记录请求体中的 Key；
- `base_url` 做 SSRF 校验：禁止私网、回环、链路本地与云元数据地址；非本机地址必须 HTTPS。

## 成本

- 连接可填写 `input_price_per_1k` / `output_price_per_1k`；
- 不填时按 BYOK 处理：`llm_calls.cost = 0`，只统计 token，平台不计算金额；
- `llm_calls.billing_mode` 区分 `PLATFORM` / `BYOK`。

## 相关文件

- `alembic/versions/0079_model_connections.py`
- `src/xing/models/model_connection.py`
- `src/xing/services/model_connection_service.py`
- `src/xing/api/v1/identity/model_connections.py`
- `src/xing/agents/model_resolver.py`
- `desktop/src/components/ModelConnectionsPanel.vue`
