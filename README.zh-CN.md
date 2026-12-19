<div align="center">

# `ddlcanvas`

**零依赖将任意 SQL DDL（PostgreSQL、MySQL、SQLite `.sql`）或在线 SQLite `.db` 数据库一键转换为暗黑玻璃风 CSS 动画 SVG ER 图、交互式浏览器架构画布、外键与缺失索引诊断引擎（Schema Doctor）、拓扑合成种子数据生成器以及 `stdio` MCP 服务器。**

[![Schema Verified](assets/badge.svg)](https://github.com/chuanfeng-he/ddlcanvas)
[![CI](https://github.com/chuanfeng-he/ddlcanvas/actions/workflows/ci.yml/badge.svg)](https://github.com/chuanfeng-he/ddlcanvas/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-38bdf8.svg)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-0-10b981.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-818cf8.svg)](LICENSE)

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-chuanfeng-he-ddlcanvas-c7cf03f9/badge.svg)](https://www.tensorblock.co/mcp/servers/github-chuanfeng-he-ddlcanvas-c7cf03f9)

[**English**](README.md) | [**简体中文**](README.zh-CN.md)

</div>

<p align="center">
  <img src="assets/demo.svg" alt="ddlcanvas 暗黑模式动态 SVG ER 图演示" width="100%" />
</p>

> *上方头图（`assets/demo.svg`）由 `ddlcanvas render --demo` 直接生成 —— 纯矢量 SVG 结合 CSS `@keyframes` 外键曲线脉冲动画，无需任何 JavaScript 即可在 GitHub `README.md` 中原生渲染。*

---

## 核心特性

1. **Sugiyama 分层拓扑与暗黑动画 SVG ER 图（`layout_svg`）**：自动按父表到子表进行拓扑分层，通过重心启发式算法（Barycenter Heuristic）最小化连线交叉，绘制鸦爪（Crow's-Foot `1 ──< *`）基数标记、`PK` 金色主键徽章与 `FK` 青色外键徽章，内置 `midnight`、`emerald`、`blueprint` 三套主题，并支持导出 **Mermaid `erDiagram`** 与 **DBML**。
2. **多方言 SQL DDL 解析与 SQLite `.db` 直接内省（`ddl_parser`）**：支持 PostgreSQL、MySQL、SQLite 的 `CREATE TABLE`、`PRIMARY KEY`、`FOREIGN KEY ... ON DELETE ...`、`CREATE INDEX`、`ALTER TABLE ... ADD CONSTRAINT`，并可通过 `PRAGMA table_list` / `table_xinfo` / `foreign_key_list` / `index_list` 以纯只读模式直接解析 `.db` / `.sqlite` 文件。
3. **数据库架构与性能体检医生（`DDL001`–`DDL008`）**：精准检测未建索引的外键列（防止父表删除/更新触发全表锁扫描）、缺失主键、悬空外键引用、浮点数金额列、循环外键与深层 `ON DELETE CASCADE` 级联链、冗余左前缀索引、跨外键 ID 类型不匹配等隐患，自动输出可直接执行的修复 SQL。
4. **确定性拓扑合成种子数据生成（`seed_synth`）**：基于 Kahn 拓扑排序确保父表优先写入，结合字段语义与 `CHECK (... IN (...))` 约束生成 100% 满足外键引用完整性的 `INSERT` SQL 脚本或 JSONL 数据集。
5. **交互式浏览器架构画布（`studio`）与 `stdio` MCP 服务（`mcp`）**：本地 `127.0.0.1` 双栏实时 DDL 编辑器 + 拖拽/缩放/悬停血缘高亮 ER 画布 + 一键应用修复 SQL（支持 `--export-html` 导出单文件离线 HTML），内置 `ddlcanvas mcp` 供 AI 编程助手直接调用。

---

## 快速上手

```bash
pip install ddlcanvas

# 1. 渲染动画 SVG ER 图（或导出 Mermaid / DBML）
ddlcanvas render schema.sql -o docs/schema.svg --theme midnight
ddlcanvas render app.sqlite -o docs/app_erd.svg --theme emerald
ddlcanvas render schema.sql --format mermaid -o docs/schema.mmd
ddlcanvas render schema.sql --format dbml -o docs/schema.dbml

# 2. 运行 Schema Doctor 架构体检并输出修复 SQL
ddlcanvas audit --demo
ddlcanvas audit schema.sql --fail-on high
ddlcanvas audit schema.sql --format sql > fix_indexes.sql

# 3. 生成满足外键拓扑顺序的合成种子数据
ddlcanvas seed schema.sql --rows 10 --seed 42 -o seed.sql
ddlcanvas seed app.db --rows 20 --format jsonl -o seed.jsonl

# 4. 启动本地交互式浏览器 ER 画布或导出单文件 HTML
ddlcanvas studio --demo
ddlcanvas studio schema.sql --export-html canvas.html
```

---

## Schema Doctor 诊断规则一览（`DDL001`–`DDL008`）

| 规则编号 | 严重级别 | 检测项 | 自动修复 SQL / 建议 |
| :--- | :---: | :--- | :--- |
| **`DDL001`** | `HIGH` | **外键列缺少覆盖索引** | 自动输出 `CREATE INDEX idx_<table>_<cols> ON <table> (<cols>);`，消除父表删除/更新全表扫描与慢 `JOIN`。 |
| **`DDL002`** | `HIGH` | **数据表缺少 `PRIMARY KEY`** | 输出 `ALTER TABLE ... ADD PRIMARY KEY`，保障行唯一标识与逻辑复制安全。 |
| **`DDL003`** | `CRITICAL` | **外键指向不存在的目标表或列** | 拦截指向不存在的表、列或复合列数量不匹配的外键定义。 |
| **`DDL004`** | `HIGH` | **金额/货币字段使用二进制浮点数** | 检测 `price`、`amount`、`balance`、`cost`、`fee` 使用 `FLOAT`/`REAL`/`DOUBLE`，建议改为 `NUMERIC` 或整型分（`*_cents`）。 |
| **`DDL005`** | `MEDIUM` | **循环外键依赖或深层 `CASCADE` 链** | 检测多表循环外键、`NOT NULL` 自引用死锁以及深度 ≥ 3 跳的 `ON DELETE CASCADE` 级联删除链。 |
| **`DDL006`** | `MEDIUM` | **冗余重复或严格左前缀索引** | 当索引 `A` 是同表索引 `B` 的严格左前缀或完全重复时输出 `DROP INDEX`。 |
| **`DDL007`** | `LOW` | **超宽表（>35 列）或跨外键 ID 类型不匹配** | 检测超过 35 列的宽表以及 `INT` 引用 `BIGINT`/`UUID`/`TEXT` 等跨边界类型隐患。 |
| **`DDL008`** | `LOW` | **Postgres 无时区时间戳或明文密码列名** | 检测 PostgreSQL 中未使用 `TIMESTAMPTZ` 的 `TIMESTAMP` 列，以及命名为 `password` 而非 `password_hash` 的列。 |

---

## AI 编程智能体 MCP 配置

支持标准 JSON-RPC 2.0 `stdio` 协议（同时兼容 `Content-Length` 与 NDJSON 帧格式）：

```json
{
  "mcpServers": {
    "ddlcanvas": {
      "command": "ddlcanvas",
      "args": ["mcp"]
    }
  }
}
```

提供的 MCP 工具：
- `schema_inspect_erd`：解析 `.sql` 或 `.db`，返回拓扑表顺序、外键关系图以及 `mermaid` / `dbml` / `svg` / `json` 图表。
- `schema_audit_health`：执行 `DDL001`–`DDL008` 全量诊断并返回健康分与修复 SQL。
- `schema_generate_seed`：生成确定性拓扑外键对齐的 `sql` 或 `jsonl` 测试种子数据。

## 开源协议

基于 [MIT License](LICENSE) 开源发布。
