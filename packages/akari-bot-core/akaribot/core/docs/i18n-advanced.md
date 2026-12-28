---
title: 本地化（进阶）
order: 61
tab_group: i18n
tab_label: 进阶
---

# 本地化（进阶）

本文说明模板插值、会话语言覆盖与运行时语言快照机制。基础用法参见[本地化](i18n.md)。

## 模板插值

- **动态插值**：使用 `${name}`，占位符名称按含义使用英文并与调用处关键字参数一一对应。 <DocHint label="保留参数" kind="limit" text="勿与 `key`、`fallback`、`locale_failed_prompt`、`disable_joke` 重名。" />
- **平台术语**：`{TERM:...}` 由 `locales/terms/<语言>.json` 按平台替换措辞（例如“场景”“群组”）。

## 会话语言

全局默认语言由 `BaseConfig.default_locale` 控制，单个场景可通过 <CommandInline command="setup locale <lang>" /> 覆盖并保存在 `TargetUnionInfo.locale`。

## 运行时机制

- 运行时快照由 `build_locale_snapshot(lang_list, collect_locale_paths(), "akari-bot")` 构建，`core` 目录排列在最前。
- `msg.t` 与 `I18NContext` 按 `TargetUnionInfo.locale` 解析文案。若需要对已拼接的字符串再次替换文案键，可调用 `Locale.t_str(text)`，未匹配内容保持原样。

## 相关文档

- 纯文本内嵌 `{I18N:...}` 标记的用法，参见[占位符](placeholders.md)。
- 配置注释的命名与重写机制，参见[配置](config.md#补充字段注释)。
- `I18NMessageChain` 多语言消息链说明，参见[消息 API（进阶）](message-api-advanced.md#消息链)。
