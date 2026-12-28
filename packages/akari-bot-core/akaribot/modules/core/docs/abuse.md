---
order: 15
---

# abuse

管理用户的警告次数、临时封禁、黑白名单与场景屏蔽，命令仅限超级用户执行。

## 警告管理

### `abuse check`

<CommandUsage usage="abuse check <user>" :params="['user=带平台前缀的用户完整 ID']" permission="superuser" :aliases="['ae check']" />

查看用户的警告次数、临时封禁与黑白名单状态。<DocHint kind="rule" label="建档确认" text="数据库中尚无该用户的 Union 记录时，机器人会先请求确认再创建。" />

<ChatExample
  :messages="[
    { role: 'user', text: '~abuse check QQ|284719305' },
    {
      role: 'bot',
      lines: [
        { key: 'core.message.abuse.check.warns', params: { sender: 'QQ|284719305', warns: 2 } },
        { key: 'core.message.abuse.check.banned' },
      ],
    },
  ]"
/>

### `abuse warn`

<CommandUsage usage="abuse warn <user> [<count>]" :params="['user=带平台前缀的用户完整 ID', 'count=增加的警告次数，默认为 1']" permission="superuser" :aliases="['ae warn']" />

增加指定用户的警告次数，`<count>` 默认为 1。<DocHint kind="rule" label="联动规则">累计超过 `tos_warning_counts` 且不在白名单时加入黑名单。临时封禁由 `tos` Hook 执行，参见 [tos](tos.md)。</DocHint>

<ChatExample
  :messages="[
    { role: 'user', text: '~abuse warn QQ|284719305' },
    { role: 'bot', key: 'core.message.abuse.warn.success', params: { sender: 'QQ|284719305', count: 1, warn_count: 3 } },
  ]"
/>

### `abuse revoke`

<CommandUsage usage="abuse revoke <user> [<count>]" :params="['user=带平台前缀的用户完整 ID', 'count=减少的警告次数，默认为 1']" permission="superuser" :aliases="['ae revoke']" />

减少指定用户的警告次数，`<count>` 默认为 1。

<ChatExample
  :messages="[
    { role: 'user', text: '~abuse revoke QQ|284719305' },
    { role: 'bot', key: 'core.message.abuse.revoke.success', params: { sender: 'QQ|284719305', count: 1, warn_count: 2 } },
  ]"
/>

### `abuse clear`

<CommandUsage usage="abuse clear <user>" :params="['user=带平台前缀的用户完整 ID']" permission="superuser" :aliases="['ae clear']" />

将指定用户的警告次数清零。

<ChatExample
  :messages="[
    { role: 'user', text: '~abuse clear QQ|284719305' },
    { role: 'bot', key: 'core.message.abuse.clear.success', params: { sender: 'QQ|284719305' } },
  ]"
/>

### `abuse untempban`

<CommandUsage usage="abuse untempban <user>" :params="['user=带平台前缀的用户完整 ID']" permission="superuser" :aliases="['ae untempban']" />

解除临时封禁，具体处理交由 `tos.remove_temp_ban` Hook 执行。

<ChatExample
  :messages="[
    { role: 'user', text: '~abuse untempban QQ|284719305' },
    { role: 'bot', key: 'core.message.abuse.untempban.success', params: { sender: 'QQ|284719305' } },
  ]"
/>

## 黑白名单

### `abuse ban`

<CommandUsage usage="abuse ban <user>" :params="['user=带平台前缀的用户完整 ID']" permission="superuser" :aliases="['ae ban']" />

将用户加入黑名单。<DocHint kind="detail" label="互斥规则" text="同时将用户移出白名单。" />

<ChatExample
  :messages="[
    { role: 'user', text: '~abuse ban QQ|284719305' },
    { role: 'bot', key: 'core.message.abuse.ban.success', params: { sender: 'QQ|284719305' } },
  ]"
/>

### `abuse unban`

<CommandUsage usage="abuse unban <user>" :params="['user=带平台前缀的用户完整 ID']" permission="superuser" :aliases="['ae unban']" />

将指定用户移出黑名单。

<ChatExample
  :messages="[
    { role: 'user', text: '~abuse unban QQ|284719305' },
    { role: 'bot', key: 'core.message.abuse.unban.success', params: { sender: 'QQ|284719305' } },
  ]"
/>

### `abuse trust`

<CommandUsage usage="abuse trust <user>" :params="['user=带平台前缀的用户完整 ID']" permission="superuser" :aliases="['ae trust']" />

将用户加入白名单。<DocHint kind="rule" label="白名单效果" text="同时将用户移出黑名单。白名单中的用户不会因警告被封禁。" />

<ChatExample
  :messages="[
    { role: 'user', text: '~abuse trust QQ|284719305' },
    { role: 'bot', key: 'core.message.abuse.trust.success', params: { sender: 'QQ|284719305' } },
  ]"
/>

### `abuse distrust`

<CommandUsage usage="abuse distrust <user>" :params="['user=带平台前缀的用户完整 ID']" permission="superuser" :aliases="['ae distrust']" />

将指定用户移出白名单。

<ChatExample
  :messages="[
    { role: 'user', text: '~abuse distrust QQ|284719305' },
    { role: 'bot', key: 'core.message.abuse.distrust.success', params: { sender: 'QQ|284719305' } },
  ]"
/>

## 场景屏蔽

### `abuse block`

<CommandUsage usage="abuse block <target>" :params="['target=带 QQ|Group| 前缀的场景 ID']" permission="superuser" platforms="QQ" :aliases="['ae block']" />

屏蔽指定 QQ 群聊场景。<DocHint kind="limit" label="限制" text="仅在 QQ 平台可用。\n`<target>` 必须带有 `QQ|Group|` 前缀，且禁止指定为当前场景。" />

<ChatExample
  scope="qq.group"
  :messages="[
    { role: 'user', text: '~abuse block QQ|Group|736194825' },
    { role: 'bot', key: 'core.message.abuse.block.success', params: { target: 'QQ|Group|736194825' } },
  ]"
/>

### `abuse unblock`

<CommandUsage usage="abuse unblock <target>" :params="['target=带 QQ|Group| 前缀的场景 ID']" permission="superuser" platforms="QQ" :aliases="['ae unblock']" />

解除对指定 QQ 群聊场景的屏蔽。<DocHint kind="limit" label="限制" text="仅在 QQ 平台可用。" />

<ChatExample
  scope="qq.group"
  :messages="[
    { role: 'user', text: '~abuse unblock QQ|Group|736194825' },
    { role: 'bot', key: 'core.message.abuse.unblock.success', params: { target: 'QQ|Group|736194825' } },
  ]"
/>
