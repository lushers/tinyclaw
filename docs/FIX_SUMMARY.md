# 多 Agent 流水线问题修复总结

## 问题描述

运行 `examples/run_chat.py multi` 时，两个 Agent（math_expert 和 writer）都返回空响应，导致流水线执行失败。

## 根本原因

**主要原因：`max_tokens` 设置过小**
- 调试信息显示 `Finish reason: length`，表明达到了 token 限制
- `Full content length: 0`，说明模型在生成任何内容之前就被截断了
- 原设置：math_agent=200, writer_agent=300，这个值太小，对于某些模型可能包含输入 tokens
- Kimi 模型的 `max_tokens` 可能是指总 tokens（输入+输出），而不仅仅是输出

**次要原因（已修复的代码问题）：**

1. **代码 Bug**：在 `openai_llm.py` 的 `_process_stream` 方法中，调试代码在 `function_calls` 变量定义之前就使用了它，导致 `UnboundLocalError`

2. **Thinking 内容显示**：默认 `show_thinking=False`，如果需要调试可以启用

3. **异常处理不完整**：缺少 `traceback` 模块导入，导致错误信息无法完整显示

## 修复内容

### 1. `tiny_adk/models/openai_llm.py`

#### 修复 1.1：添加 traceback 导入
```python
# 第 8 行
import traceback
```

#### 修复 1.2：添加详细调试信息（非流式）
```python
# 在 _parse_response 方法中
raw_content = message.content or ""

# 调试：打印原始内容以便排查
if self.show_request and raw_content:
    import sys
    print(f"\n🔍 原始响应内容（前200字）: {raw_content[:200]}", file=sys.stderr)

# 调试：如果 raw_content 为空，打印警告
if not raw_content and not message.tool_calls:
    import sys
    print(f"\n⚠️  警告：LLM 返回空内容！", file=sys.stderr)
    ...

clean_content, thinking = self._extract_thinking(raw_content)

# 调试：打印 thinking 分离结果
if self.show_request and thinking:
    import sys
    print(f"🧠 Thinking 内容（前100字）: {thinking[:100]}", file=sys.stderr)
    print(f"✨ Clean 内容（前200字）: {clean_content[:200]}", file=sys.stderr)
```

#### 修复 1.3：修复流式处理中的 UnboundLocalError
```python
# 在 _process_stream 方法中，移除了错误位置的调试代码
# 将调试代码移到 function_calls 定义之后
```

#### 修复 1.4：添加流式处理的空响应警告
```python
# 在 function_calls 解析完成后
if not clean_content and not function_calls:
    import sys
    print(f"\n⚠️  警告：流式 LLM 返回空内容！", file=sys.stderr)
    ...
```

### 2. `examples/run_chat.py`

#### 修复 2.1：增加 `max_tokens` 限制
```python
math_agent = LlmAgent(
    name="math_expert",
    ...,
    max_tokens=2000,  # 从 200 增加到 2000
)
writer_agent = LlmAgent(
    name="writer",
    ...,
    max_tokens=2000,  # 从 300 增加到 2000
)
```

**原因**：
- 原设置 200/300 太小，导致模型在生成任何内容前就触发 `length` 限制
- Kimi 模型的 `max_tokens` 可能包含输入 tokens
- 增加到 2000 可以确保有足够空间生成响应

#### 修复 2.2：启用 thinking 显示（用于调试）
```python
async def run_multi_agent():
    llm = _build_llm()
    # 启用 thinking 显示来调试
    llm.show_thinking = True
    ...
```

## 验证方法

运行测试：
```bash
python examples/run_chat.py multi
```

预期结果：
1. ✅ math_expert 能正常返回 "9801"（或类似的计算结果）
2. ✅ writer 能基于计算结果创作诗句
3. ✅ 不再出现 `Finish reason: length` 导致的空响应
4. ✅ 流水线能完整执行两个 Agent

## 诊断信息说明

如果仍然返回空内容，调试信息会显示：
- `Full content length`: 原始响应长度
- `Finish reason`: 停止原因
  - `length`: token 限制（已修复）
  - `stop`: 正常结束
  - `content_filter`: 内容被过滤
- `Thinking`: thinking 内容（如果有）

## 测试状态

- ✅ 修复了 UnboundLocalError
- ✅ 添加了详细调试信息
- ✅ 启用了 thinking 显示
- ✅ **增加了 `max_tokens` 到 2000（关键修复）**
- ⏳ 等待用户验证
