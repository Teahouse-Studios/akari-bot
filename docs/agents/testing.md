# 测试

本文记录用例的编写规范与运行方式。框架细节参见 `packages/akari-bot-testing/akaribot/testing/docs/index.md` 与 `packages/akari-bot-testing/akaribot/testing/docs/writing-tests.md`。

测试数量本身也是维护成本，冗余用例会延长 CI 运行时间并掩盖真实的失败信息。新增测试前先确认删除该用例会遗漏哪个真实缺陷，无法说明时无需编写。

## 运行

- 仓库级脚本测试位于 `.agents/scripts/tests/`、`.github/scripts/tests/` 与 `tools/tests/`，使用 `.venv/bin/python -m pytest .agents/scripts/tests .github/scripts/tests tools/tests` 运行。包内用例位于 `packages/<包名>/tests/` 与 `packages/<分类>/<包名>/tests/`，使用 `.venv/bin/python -m pytest packages/<包名>/tests` 或 `akaribot.testing` 运行，根目录 `tester.py` 是 `akaribot.testing` 的兼容入口。
- 本机仅运行与改动相关的入口（`.venv/bin/python -m akaribot.testing.run_one <包内用例路径> [入口名称]`），全量测试留给 CI 执行。
- 必须设置 `CI=1`，否则运行器中无 `Expectation` 的用例会调用 `input()` 等待人工复核。设置 `CI=1` 时这些用例转为 SKIP，全量测试运行结束后输出 `junit.xml`。
- 并发执行通过 `-j / --workers <N|auto>` 控制（`python -m akaribot.testing` 与 `akaribot test` 均支持正整数或 `auto`）。非交互模式或 `CI=1` 下待执行入口多于 1 个时默认启用 `auto`，交互模式或仅运行单个入口时回退至 `1`，传入 `-j 1` 可强制单进程串行。
- pytest 前端的单个用例超时时间通过 `@pytest.mark.akari_timeout` 或 `AKARI_TEST_TIMEOUT` 调整。测试中途需要重建内存数据库与模块注册表时请求 `fresh_db` fixture。
- 全量测试的失败用例必须与已知失败清单（`.agents/scripts/test_baseline.txt`）按名称一一对应，通过 `.agents/scripts/check_test_baseline.py` 核对。只读测试使用独立的已知失败清单 `.agents/scripts/test_baseline_readonly.txt`。
- CI 通过 `.github/scripts/test_shard.py` 按加权最长耗时优先（LPT）策略将用例拆分为多个分片并行执行，支持传入 `--junit` 复用历史耗时。各分片的 JUnit 报告合并后再与已知失败清单核对，调整分片数无需改动清单。
- 避免使用固定 `sleep` 等待，需要超时等待时改用 `akaribot.testing.timing.TIME_SCALE`。

## 编写

- 先搜索再编写。新增前使用 `grep` 检查现有测试是否已覆盖同一行为。已覆盖则扩展原用例，避免新建用例。
- 修改行为时应同步替换旧测试，避免新旧并存。删除功能必须同时删除对应测试与对应包 `tests/fixtures/` 中未被引用的 fixture。
- 仅检查可观察行为，包括返回值、发出的消息、持久化结果、权限与安全判定，避免检查模拟对象的调用次数、私有属性、私有函数或日志原文。
- 校验命令输出时按内容类型分层选用匹配器。
  - 输出包含动态数据、媒体元素或平台操作时，校验动态取值、标识或消息结构（例如对动态值使用 `Contains`、`ContainsAll`，或使用 `Exist`、`ActionContains`），避免依赖周围的中文提示文案。
  - 输出为固定提示、状态消息、错误分支或权限拒绝时，使用 `HasI18N("key", **参数)` 校验本地化键名与关键参数。
  - 仅在本地化或格式化相关测试（例如 `test_i18n.py` 与 `test_term_locale.py`）中直接校验渲染后的中文文案。
- 构造器与默认值、常量、getter/setter、标准库或第三方库的直接转发，以及仅验证无异常的基本检查用例，均可省略测试。
- 同一行为仅编写 1 个用例。不同输入变体应在同一用例内通过参数表或遍历覆盖，避免为每个变体单独注册 `tester.test`。
- 修复缺陷时，仅在现有测试未覆盖该场景时补充回归用例，并放入该功能原有的测试文件中。
- 避免编写重复的对称用例。代码路径相同的对称场景（例如发送方与目标方、群聊与私聊，或在各平台重复验证“缺失媒体被跳过”）仅需测试其一，仅当代码路径确实存在分支差异时才分别覆盖。
- 安全与权限判定、数据迁移与一致性、并发与锁，以及每个功能的主路径必须保留，禁止为精简而删除。
- 每个 `_test_` 函数必须由 `tester.test` 注册，未注册的函数属于无效代码。
- 按主题组织文件，每个功能（模块、适配器或子系统）对应 1 个测试文件，新增用例直接追加至该文件中，避免新建 `test_more_*`、`test_*_more`、`test_*_fixes` 这类零散补充文件。
- 测试按归属目录存放。
  - 包内单元与集成用例存放在 `packages/<包名>/tests/` 与 `packages/<分类>/<包名>/tests/`。
  - 包级 HTTP 与 WebRender fixture 存放在 `packages/<分类>/<包名>/tests/fixtures/{http,webrender}/`。
  - RPC 辅助进程存放在 `packages/akari-bot-core/tests/helpers/`。
  - 仓库级脚本测试存放在 `.agents/scripts/tests/`、`.github/scripts/tests/` 与 `tools/tests/`。
- 集成测试为每条命令仅保留 1 条主路径，以及行为不同的必要错误路径。能用纯函数单元测试覆盖的逻辑应当写成单元测试，因为集成测试依赖录制的 HTTP fixture。
- 用例描述（`tester.test` 的第二个参数）描述被验证的行为，省略实现细节。测试中同样遵守“仅描述当前状态”的注释约定。

## 环境

- 测试运行时隔离本机配置，`akaribot.testing` 会将配置模板部署至临时目录（`AKARI_CONFIG_PATH`）并叠加测试覆盖项。
- 需要非默认配置值时，使用 `mock_config(CoreConfig, 字段=值)` 在进程内覆盖（直接在内存中生效，无需读写配置文件），且字段必须是模板类中已声明的项。
- 集成测试直接调用生产 `parser()`，测试环境由 `MockEnvironment` 预置超级用户身份、启用全部模块并停用服务条款（ToS）。HTTP 请求由 `load_http_fixtures()` 从 `packages/<分类>/<包名>/tests/fixtures/http/` 自动发现并回放。
- 需要验证平台过滤、模块启用状态或权限判定时，可向 `tester.integrate` 或 `@case` 传入 `platform`、`require_enable`、`superuser` 或 `admin`。
