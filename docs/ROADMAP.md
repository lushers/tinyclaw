# python-claw 功能路线图

## 当前已实现（可以运行）

| 模块 | 说明 | 对应 OpenClaw |
|------|------|--------------|
| `LlmAgent` + `SimpleFlow` | Reason-Act 循环，工具调用 | `pi-embedded-runner` + `runEmbeddedPiAgent` |
| `SequentialAgent` / `LoopAgent` | 多 Agent 编排 | 内部 orchestration |
| `Tool` / `@tool` | 工具装饰器，async/sync | `AgentTool` |
| `SessionService` / `SQLiteSessionService` | 会话存储 | `session-service.ts` |
| `ClawRunner` | Session Lane + 重试循环 | `run.ts:runEmbeddedPiAgent` |
| `HookRegistry` (10 个 hooks) | 生命周期钩子 | `plugin-hooks.ts` (26 个) |
| `AuthProfileStore` | 多 API Key 轮换 + cooldown | `auth-profile.ts` |
| `SessionCompactor` | 上下文截断/LLM 总结 | `session-compactor.ts` |
| `ToolPolicy` 管道 | allow/deny 工具过滤 | `tool-policy-pipeline.ts` |
| `PluginRegistry` / `PluginSpec` | 插件系统 | `plugin-loader.ts` |
| `ChannelPlugin` 抽象 + Telegram/Discord 适配器 | 消息渠道 | `channel-plugin.ts` |
| `Router` / `RouteRule` / `SessionKey` | 消息路由 | `resolve-route.ts` |
| `Dispatcher` | 入站消息分发 | `dispatch.ts` |
| `Gateway` (FastAPI + WebSocket) | 对外网关 | `gateway.ts` |
| CLI (`claw agent/gateway/channels/session`) | 命令行接口 | `build-program.ts` |

---

## 尚未实现（OpenClaw 有，python-claw 没有）

### P0 - 核心功能缺口

#### 1. 子代理系统（Subagent System）
**对应**：`src/agents/subagent-registry.ts`、`sessions_spawn` 工具

```
功能：
- 运行时动态孵化子 Agent（一次性 run 模式 vs 持久 session 模式）
- 子 Agent 深度限制（防止无限递归）
- 父子 Agent 双向通信
- 子 Agent 生命周期管理（超时、清理）
- `spawn_agent` 内置工具暴露给 LlmAgent

实现位置：claw/subagent/
```

#### 2. 内置工具集（Built-in Tools）
**对应**：`src/agents/openclaw-tools.ts`

```
工具名称          说明
web_search        网页搜索（集成 Tavily/Brave/DuckDuckGo）
web_fetch         抓取网页内容（Playwright headless）
bash              安全执行 Shell 命令（可选 Docker 沙箱）
read_file         读取文件
write_file        写入文件
edit_file         编辑文件（diff 应用）
send_message      向指定渠道发送消息
spawn_agent       孵化子代理
image             图片理解（传给 Vision 模型）

实现位置：claw/tools/builtin/
```

#### 3. 扩展 Hooks（补全 26 个）
**对应**：`src/plugins/types.ts` (26 个 hook)

```
当前实现 10 个，缺少：
- subagent_spawning / subagent_ended
- before_compaction / after_compaction
- session_start / session_end
- before_reset
- before_message_write
- tool_result_persist
- gateway_start / gateway_stop
- before_tool_filter（工具策略钩子）
- message_received_raw（原始消息，渠道层面）

实现位置：claw/hooks/registry.py（追加到 HOOK_NAMES）
```

### P1 - 生产质量

#### 4. Token 感知上下文管理
**对应**：`src/agents/pi-embedded-runner/run.ts:676`（上下文溢出检测）

```
功能：
- 在每次 LLM 调用前估算 token 数（tiktoken）
- 超过阈值时主动触发压缩（而非等 API 报错）
- 支持不同模型的 token 窗口配置

实现位置：claw/compaction/token_counter.py
```

#### 5. 更多渠道适配器
**对应**：`src/slack`、`src/signal`、`src/web`（WhatsApp）

```
已有：Telegram、Discord
缺少：Slack、Signal、WhatsApp（selenium-based）、Line、SMS

实现位置：claw/channels/<name>/adapter.py
```

#### 6. JSONL 会话持久化
**对应**：OpenClaw Pi session JSONL 格式

```
功能：
- 与 SQLite 并列的 JSONL 文件存储后端
- 便于调试（人类可读）
- 支持 session replay

实现位置：claw/core/session/jsonl_service.py
```

### P2 - 高级功能

#### 7. ACP（Agent Client Protocol）
**对应**：`src/acp/runtime/types.ts`

```
功能：
- 标准化外部 Agent 接入 python-claw 网关的协议
- ACP 注册表 + 心跳检测
- 外部 Agent 工具暴露

实现位置：claw/acp/
```

#### 8. Skill 文件系统
**对应**：`.agents/skills/` + `SKILL.md` 加载

```
功能：
- 扫描目录下的 SKILL.md 文件
- 自动注入 system_prompt
- 支持技能注册/卸载

实现位置：claw/skills/
```

#### 9. Canvas / 结构化输出
**对应**：`src/canvas-host/`

```
功能：
- LLM 输出结构化 JSON（Pydantic 模型驱动）
- Server-Sent Events 流式推送
- 前端渲染接口

实现位置：claw/canvas/
```

#### 10. 沙箱执行（Docker）
**对应**：`src/sandbox/`

```
功能：
- bash 工具在 Docker 容器内运行
- 文件读写隔离
- 超时强制终止

实现位置：claw/sandbox/
```

---

## 推荐下一步顺序

```
1. built-in tools（web_search、bash、read/write_file）→ 大幅提升实用性
2. subagent system → 解锁复杂任务分解
3. token-aware compaction → 生产稳定性
4. 补全 hooks（26 个）→ 插件生态完整
5. 更多渠道（Slack、Signal）→ 扩大覆盖
```
