"""
claw/runner/errors.py - Runner 错误类型定义

对应 OpenClaw 在重试循环中捕获的错误类型（run.ts 主循环）。
Runner 根据不同错误类型采取不同策略：
  - ContextTooLongError  → 压缩 session 历史后重试
  - RateLimitError       → 指数退避后重试（切换 auth profile）
  - AuthError            → 切换到下一个 auth profile
  - ModelNotSupportError → 降级 thinking level
"""


class ClawRunnerError(Exception):
    """Runner 基础异常"""


class ContextTooLongError(ClawRunnerError):
    """上下文超过模型限制，需要压缩（compaction）"""


class RateLimitError(ClawRunnerError):
    """API 限流，需要退避重试"""
    def __init__(self, message: str = "", retry_after_seconds: float = 30.0):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class AuthError(ClawRunnerError):
    """认证失败，需要切换 auth profile"""


class ModelNotSupportError(ClawRunnerError):
    """模型不支持某功能（如 thinking），需要降级"""


class MaxRetriesExceededError(ClawRunnerError):
    """超过最大重试次数"""
    def __init__(self, iterations: int):
        super().__init__(f"Exceeded max run loop iterations ({iterations})")
        self.iterations = iterations
