"""知识库：上传、解析、索引。

子模块按职责分：

    parser.py     字节 → 文本（PDF / DOCX / Markdown / 纯文本 / 网页）
    chunker.py    文本 → 带 token 数的块（递归切分 + 重叠）
    embedding.py  批量向量化（走 runtime 记账，按模型的行数上限分批）
    handler.py    两个任务：``parse_knowledge`` 写条目、``embed_knowledge`` 写切片
"""
