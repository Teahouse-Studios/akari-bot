---
title: 数据库（进阶）
order: 51
tab_group: database
tab_label: 进阶
---

# 数据库（进阶）

本文说明 Union 实体表、跨表并发写入、双连接布局、数据库迁移与热重载机制。模型定义参见[数据库](database.md)。

## Union 实体

所有业务数据统一关联至 4 张核心 Union 表：

| 表名 | 关键列 | 说明 |
| --- | --- | --- |
| `sender_union_info` | `union_id` | 保存用户数据，包括 `blocked`、`trusted`、`superuser`、`warns`、`petal` 与 `sender_data` |
| `sender_union_bind` | `sender_id` → `union_id` | 平台账号到用户 Union 的映射 |
| `target_union_info` | `union_id` | 保存场景数据，包括 `muted`、`locale`、`modules`、`custom_admins`、`banned_users` 与 `target_data` |
| `target_union_bind` | `target_id` → `union_id`、`channel_id` | 平台场景到场景 Union 的映射及消息通道编号 |

常用操作规则：

- **解析或创建**：调用 `resolve_union(id, create=True)` 获取所属 Union，记录不存在时自动创建。
- **通道去重**：同一 Union 下共享 `channel_id` 的场景属于同一消息通道，主动推送按通道仅投递一次。
- **关联清理**：调用 `delete_union()` 可清理该 Union 作用域下的全部记录。 <DocHint label="清理校验" kind="rule" text="`delete_union()` 会先校验外部引用，再清理记录。" />

## 并发写入

- **安全更新 JSON 字段**：场景数据（`config_module()`、`switch_mute()`、`edit_target_data()`）与用户数据（`edit_sender_data()`）的内置方法均在事务内加行锁更新，避免并发覆盖。

跨表写入同一 Union 时，必须先进入 `union_mutation()`，再在 `default` 事务中锁定 Union 行，且查询与写入必须共用同一 `connection`。

示例：

```python
from tortoise.transactions import in_transaction

from akaribot.core.api import SenderUnionInfo, union_mutation


async def bind(union_id: str, username: str) -> bool:
    async with union_mutation():
        async with in_transaction("default") as connection:
            current = await (
                SenderUnionInfo.filter(union_id=union_id)
                .using_db(connection)
                .select_for_update()
                .first()
            )
            if not current:
                return False
            await MyModuleData.update_or_create(
                union_id=union_id,
                defaults={"payload": {"username": username}},
                using_db=connection,
            )
            return True
```

## 双连接布局

`init_db()` 注册 2 个独立的 Tortoise 对象关系映射（ORM）连接：

| 连接 | 默认连接字符串 | 应用 | 用途 |
| --- | --- | --- | --- |
| `default` | `sqlite://database/save.db` | `models` | 核心模型与各成员包业务模型 |
| `local` | `sqlite://database/local.db` | `local_models` | 敏感词缓存、外部平台活动记录等本机缓存表 |

说明：

- `default` 连接字符串由 `CoreSecretConfig.db_path` 提供。 <DocHint label="SQLite 参数" kind="detail" text="相对路径按实例根目录解析，默认启用预写日志（WAL）并设置 `busy_timeout=30000`。" />

## 数据库迁移

> “人不能两次踏进同一条河流。”——赫拉克利特
>
> 数据表结构会随版本演进，但生产数据不会自动回滚。编写与执行迁移脚本前，请先完成数据库备份。

成员包将迁移脚本存放于 `migrations/` 目录（或 `manifest.toml` 的 `migrations` 字段指定路径），每个脚本对应一条迁移记录（revision）。

示例：

```python
REVISION = "0003_union_core"
DEPENDS_ON = "0002_banned_users_and_nullable_sender"


async def upgrade(ctx):
    ...
```

说明：

- **迁移版本**：`REVISION` 不可为空，`DEPENDS_ON` 仅能指向同包内的迁移记录（未声明时按字典序执行）。
- **全局顺序**：启动时固定先执行 `core` 迁移，再按包名字典序执行各成员包迁移。 <DocHint label="记录校验" kind="detail" text="已应用记录写入 `schema_migrations` 表，按 `(package, revision)` 去重并通过 `checksum` 校验篡改。" />
- **幂等性要求**：迁移脚本必须先检查数据表或列是否存在再执行变更。 <DocHint label="方言差异" kind="limit" text="SQLite 将单条迁移与版本记录纳入同一事务，而 MySQL 的数据定义语句（DDL）会自动提交事务。" />
- **运行边界**：迁移仅在具备写入权限的初始化前阶段（`pre-init`）进程中运行，平台进程与 Server 仅读写数据。

`upgrade(ctx)` 接收的 `MigrationContext` 会按当前数据库方言生成 SQL，常用方法分为 3 类：

| 类别 | 方法 | 用途 |
| --- | --- | --- |
| 检查结构 | `has_table()`、`has_column()`、`column_is_nullable()`、`has_index()` | 执行 DDL 前检查数据表、列、可空性与索引是否存在 |
| 修改结构 | `add_column()`、`drop_column()`、`rename_table()`、`rename_column()`、`create_index()`、`generate_schemas()`、`backfill_union_binds()` | 新增列、删除列、重命名数据表、重命名列、创建索引、补充创建缺失的数据表或填充 Union 映射记录 |
| 执行 SQL | `placeholder`、`quote()`、`execute()`、`execute_script()`、`fetch_all()` | 位置参数占位符、标识符转义与直接执行原生 SQL 查询或脚本 |

## 热重载

模块安装、卸载或执行数据库维护时，框架按以下顺序切换连接：

1. `prepare_db_reload()` 在旧连接仍可用时初始化新上下文。
2. 等待 JobQueue 处理完队列中的现有任务，并使 Scheduler 进入维护时段。
3. `activate_db_reload()` 原子替换全局上下文并关闭旧连接。 <DocHint label="失败回滚" kind="detail" text="准备或切换失败时，`close_prepared_db_reload()` 丢弃新上下文并保持原有连接可用。" /> <DocHint label="退出清理" kind="detail" text="进程退出时，`close_db()` 释放连接并清理 Tortoise 的全局与任务级上下文。" />

## 相关文档

- `owned_tables` 与 `migrations` 清单字段说明，参见[模块开发（进阶）](module-development-advanced.md#模块清单)。
- `pre-init` 与维护时段调度机制，参见[架构（进阶）](architecture-advanced.md#生命周期)与 [JobQueue](queue.md)。
- 数据库相关导出符号清单，参见[公开 API](public-api.md)。
