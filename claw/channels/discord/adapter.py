"""
claw/channels/discord/adapter.py - Discord 渠道适配器（v3，原生 WebSocket）

借鉴 nanobot DiscordChannel 改用原生 WebSocket 实现，去掉 discord.py 依赖：
  - 直连 Discord Gateway WebSocket（wss://gateway.discord.gg/?v=10&encoding=json）
  - 手动处理 IDENTIFY / HEARTBEAT / RECONNECT / INVALID_SESSION
  - 用 httpx 调 REST API 发送消息（速率限制自动重试）
  - typing 持续指示：Agent 处理期间每 8s 循环发，完成后停止
  - 附件自动下载（< 20MB）并以本地路径传给 Agent
  - 断线后 5s 自动重连

依赖：pip install websockets httpx
（不再依赖 discord.py）
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Callable, Optional, TYPE_CHECKING

from claw.channels.base import (
    ChannelCapabilities,
    ChannelPlugin,
    ChannelStatus,
    InboundMessage,
    OutboundMessage,
)

if TYPE_CHECKING:
    from claw.channels.bus import MessageBus

logger = logging.getLogger(__name__)

DISCORD_API_BASE = "https://discord.com/api/v10"
DISCORD_GATEWAY_URL = "wss://gateway.discord.gg/?v=10&encoding=json"
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024  # 20 MB
MAX_MESSAGE_LEN = 2000


def _split_message(content: str, max_len: int = MAX_MESSAGE_LEN) -> list[str]:
    """按换行/空格分割长消息（优先不截断单词）。"""
    if not content:
        return []
    if len(content) <= max_len:
        return [content]
    chunks: list[str] = []
    while content:
        if len(content) <= max_len:
            chunks.append(content)
            break
        cut = content[:max_len]
        pos = cut.rfind("\n")
        if pos <= 0:
            pos = cut.rfind(" ")
        if pos <= 0:
            pos = max_len
        chunks.append(content[:pos])
        content = content[pos:].lstrip()
    return chunks


class DiscordChannel(ChannelPlugin):
    """
    Discord 渠道适配器（v3）—— 原生 WebSocket 实现。

    用法：
        channel = DiscordChannel(
            token="MTxxxxxx...",        # 不含 "Bot " 前缀，会自动加
            account_id="claw_bot",
            allowlist=["*"],
            intents=37377,             # 可选，默认覆盖所需 intent
            gateway_url="wss://...",   # 可选，一般不需要改
        )

    对应 tiny_adk.yaml：
        channels:
          discord:
            enabled: true
            token: "MTxxxxxx..."
            allowlist: ["*"]
    """

    def __init__(
        self,
        token: str,
        account_id: str = "",
        command_prefix: str = "!",
        allowlist: Optional[list[str]] = None,
        intents: int = 37377,    # GUILDS(1) + GUILD_MESSAGES(512) + DM(4096) + MESSAGE_CONTENT(32768)
        gateway_url: str = DISCORD_GATEWAY_URL,
        media_dir: Optional[str] = None,
    ) -> None:
        super().__init__(allowlist=allowlist)
        # token 兼容带/不带 "Bot " 前缀
        self._raw_token = token.removeprefix("Bot ").strip()
        self._auth_header = f"Bot {self._raw_token}"
        self._account_id = account_id or "discord_bot"
        self._prefix = command_prefix
        self._intents = intents
        self._gateway_url = gateway_url
        self._media_dir = Path(media_dir) if media_dir else Path.home() / ".claw" / "media"

        self._ws = None          # websockets 连接
        self._http = None        # httpx.AsyncClient
        self._seq: Optional[int] = None
        self._bot_user_id: Optional[str] = None   # READY 时从 Discord 获取
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._typing_tasks: dict[str, asyncio.Task] = {}

        self._on_message: Optional[Callable] = None
        self._bus: Optional["MessageBus"] = None

    @property
    def channel_id(self) -> str:
        return "discord"

    @property
    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            text=True, images=True, voice=True,
            threads=True, group_chat=True, reactions=True,
            streaming=False, typing_indicator=True,
        )

    # ==================== 核心方法 ====================

    async def send(self, message: OutboundMessage) -> None:
        """通过 Discord REST API 发送消息（速率限制自动重试）。"""
        if not self._http:
            logger.warning("[Discord] HTTP client 未初始化，无法发送消息")
            return

        url = f"{DISCORD_API_BASE}/channels/{message.peer_id}/messages"
        chunks = _split_message(message.text or "")
        if not chunks:
            return

        try:
            for i, chunk in enumerate(chunks):
                payload: dict[str, Any] = {"content": chunk}
                if i == 0 and message.reply_to_id:
                    payload["message_reference"] = {"message_id": message.reply_to_id}
                    payload["allowed_mentions"] = {"replied_user": False}
                if not await self._send_payload(url, payload):
                    break
        finally:
            await self._stop_typing(message.peer_id)

    async def send_typing(self, peer_id: str) -> None:
        """
        启动持续 typing indicator（借鉴 nanobot，每 8s 循环发直到调用 stop）。
        比 discord.py 的一次性 trigger_typing() 更贴近真实"正在输入"体验。
        """
        await self._start_typing(peer_id)

    async def listen(
        self,
        on_message: Callable[[InboundMessage], None],
        *,
        bus: Optional["MessageBus"] = None,
    ) -> None:
        """
        启动 Discord Gateway WebSocket 监听循环（含自动重连）。
        断线后等 5s 重新连接。
        """
        self._ensure_installed()
        self._on_message = on_message
        self._bus = bus

        import httpx
        self._http = httpx.AsyncClient(timeout=30.0)
        self._running = True

        while self._running:
            try:
                logger.info("[Discord] 正在连接 Gateway: %s", self._gateway_url)
                import websockets
                async with websockets.connect(self._gateway_url) as ws:
                    self._ws = ws
                    await self._gateway_loop()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("[Discord] Gateway 连接断开: %s", e)
                if self._running:
                    logger.info("[Discord] 5 秒后重连...")
                    await asyncio.sleep(5)

    async def get_status(self) -> ChannelStatus:
        """验证 Bot Token 是否有效（调 REST API，不依赖 Gateway 连接状态）。"""
        import httpx
        # 复用已有 client，或临时创建一个（供 claw channels 命令使用）
        client = self._http or httpx.AsyncClient(timeout=10.0)
        close_after = self._http is None
        try:
            resp = await client.get(
                f"{DISCORD_API_BASE}/users/@me",
                headers={"Authorization": self._auth_header},
            )
            resp.raise_for_status()
            data = resp.json()
            username = data.get("username", "")
            discriminator = data.get("discriminator", "0")
            tag = f"@{username}" if discriminator == "0" else f"@{username}#{discriminator}"
            return ChannelStatus(
                channel_id=self.channel_id,
                connected=True,
                account_id=str(data.get("id", "")),
                detail=f"{tag}  [gateway={'已连接' if self._ws else '未连接'}]",
            )
        except Exception as e:
            return ChannelStatus(channel_id=self.channel_id, connected=False, detail=str(e))
        finally:
            if close_after:
                await client.aclose()

    async def start(self) -> None:
        pass  # _running 在 listen() 中设置

    async def stop(self) -> None:
        self._running = False
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
            self._heartbeat_task = None
        for task in self._typing_tasks.values():
            task.cancel()
        self._typing_tasks.clear()
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None
        if self._http:
            await self._http.aclose()
            self._http = None

    # ==================== Gateway 协议 ====================

    async def _gateway_loop(self) -> None:
        """Discord Gateway 主循环：接收事件并分发。"""
        async for raw in self._ws:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                logger.warning("[Discord] 无效 JSON: %s", str(raw)[:100])
                continue

            op = data.get("op")
            event_type = data.get("t")
            seq = data.get("s")
            payload = data.get("d")

            if seq is not None:
                self._seq = seq

            if op == 10:
                # HELLO：开始心跳 + IDENTIFY
                interval_ms = (payload or {}).get("heartbeat_interval", 45000)
                await self._start_heartbeat(interval_ms / 1000)
                await self._identify()
            elif op == 0 and event_type == "READY":
                bot_user = (payload or {}).get("user", {})
                self._bot_user_id = str(bot_user.get("id", ""))
                logger.info(
                    "[Discord] Gateway READY — @%s (%s)",
                    bot_user.get("username"), self._bot_user_id,
                )
                self._running = True
            elif op == 0 and event_type == "MESSAGE_CREATE":
                await self._handle_message_create(payload or {})
            elif op == 7:
                # RECONNECT：服务端要求重连
                logger.info("[Discord] 服务端请求重连")
                break
            elif op == 9:
                # INVALID_SESSION
                logger.warning("[Discord] Invalid session，断开重连")
                break
            elif op == 11:
                # HEARTBEAT ACK（心跳确认，正常忽略）
                pass

    async def _identify(self) -> None:
        """发送 IDENTIFY 握手（携带 token 和 intents）。"""
        payload = {
            "op": 2,
            "d": {
                "token": self._raw_token,
                "intents": self._intents,
                "properties": {
                    "os": "linux",
                    "browser": "claw",
                    "device": "claw",
                },
            },
        }
        await self._ws.send(json.dumps(payload))

    async def _start_heartbeat(self, interval_s: float) -> None:
        """启动心跳循环（每 interval_s 秒发送一次 HEARTBEAT）。"""
        if self._heartbeat_task:
            self._heartbeat_task.cancel()

        async def _loop() -> None:
            while self._running and self._ws:
                try:
                    await self._ws.send(json.dumps({"op": 1, "d": self._seq}))
                except Exception as e:
                    logger.warning("[Discord] 心跳发送失败: %s", e)
                    break
                await asyncio.sleep(interval_s)

        self._heartbeat_task = asyncio.create_task(_loop())

    # ==================== 消息处理 ====================

    async def _handle_message_create(self, payload: dict[str, Any]) -> None:
        """处理 MESSAGE_CREATE 事件。"""
        author = payload.get("author") or {}
        if author.get("bot"):
            return

        sender_id = str(author.get("id", ""))
        channel_id = str(payload.get("channel_id", ""))
        content = payload.get("content") or ""

        if not sender_id or not channel_id:
            return

        # 触发判断：prefix 命令 / @mention / DM
        triggered = False
        channel_type = payload.get("channel_type")   # 1 = DM
        is_dm = (channel_type == 1)

        if is_dm:
            # DM 始终触发，无需前缀
            triggered = True
        elif content.startswith(self._prefix):
            # 前缀命令：去掉前缀
            content = content[len(self._prefix):].strip()
            triggered = True
        elif self._bot_user_id:
            # @mention 检测：用 READY 时获取的 bot user ID 精确匹配
            for mention in payload.get("mentions") or []:
                if str(mention.get("id", "")) == self._bot_user_id:
                    content = content.replace(f"<@{self._bot_user_id}>", "").strip()
                    content = content.replace(f"<@!{self._bot_user_id}>", "").strip()
                    triggered = True
                    break

        if not triggered:
            return

        # ACL 检查（用 sender_id|username 格式支持用户名白名单）
        username = author.get("username", "")
        acl_id = f"{sender_id}|{username}" if username else sender_id

        # 下载附件
        content_parts = [content] if content else []
        media_paths: list[str] = []
        for attachment in payload.get("attachments") or []:
            url = attachment.get("url")
            filename = attachment.get("filename") or "attachment"
            size = attachment.get("size") or 0
            if not url or not self._http:
                continue
            if size > MAX_ATTACHMENT_BYTES:
                content_parts.append(f"[附件: {filename} - 超过大小限制]")
                continue
            try:
                self._media_dir.mkdir(parents=True, exist_ok=True)
                safe_name = filename.replace("/", "_")
                file_path = self._media_dir / f"{attachment.get('id', 'att')}_{safe_name}"
                resp = await self._http.get(url)
                resp.raise_for_status()
                file_path.write_bytes(resp.content)
                media_paths.append(str(file_path))
                content_parts.append(f"[附件: {file_path}]")
            except Exception as e:
                logger.warning("[Discord] 附件下载失败 %s: %s", filename, e)
                content_parts.append(f"[附件: {filename} - 下载失败]")

        reply_to = (payload.get("referenced_message") or {}).get("id")
        final_content = "\n".join(p for p in content_parts if p) or "[空消息]"

        # typing 在 _handle_message 内部 ACL 通过后由 send_typing() 触发
        # 这里不提前调用，避免 ACL 拒绝的消息也触发 typing

        await self._handle_message(
            sender_id=acl_id,
            peer_id=channel_id,
            text=final_content,
            on_message=self._on_message,
            message_id=str(payload.get("id", "")),
            reply_to_id=reply_to,
            media=media_paths,
            metadata={
                "guild_id": payload.get("guild_id"),
                "author_id": sender_id,
                "author_name": username,
            },
            bus=self._bus,
        )

    # ==================== Typing Indicator ====================

    async def _start_typing(self, channel_id: str) -> None:
        """
        启动持续 typing indicator（借鉴 nanobot）。
        每 8s 循环调用，整个 Agent 执行期间持续显示"正在输入..."。
        调用 _stop_typing() 后停止。
        """
        await self._stop_typing(channel_id)

        async def _typing_loop() -> None:
            url = f"{DISCORD_API_BASE}/channels/{channel_id}/typing"
            while self._running:
                try:
                    await self._http.post(
                        url,
                        headers={"Authorization": self._auth_header},
                    )
                except asyncio.CancelledError:
                    return
                except Exception as e:
                    logger.debug("[Discord] typing indicator 失败: %s", e)
                    return
                await asyncio.sleep(8)

        self._typing_tasks[channel_id] = asyncio.create_task(_typing_loop())

    async def _stop_typing(self, channel_id: str) -> None:
        """停止指定频道的 typing indicator。"""
        task = self._typing_tasks.pop(channel_id, None)
        if task:
            task.cancel()

    # ==================== HTTP 辅助 ====================

    async def _send_payload(self, url: str, payload: dict[str, Any]) -> bool:
        """发送 REST API 请求，429 速率限制时自动重试（最多 3 次）。"""
        for attempt in range(3):
            try:
                resp = await self._http.post(
                    url,
                    headers={"Authorization": self._auth_header, "Content-Type": "application/json"},
                    json=payload,
                )
                if resp.status_code == 429:
                    data = resp.json()
                    retry_after = float(data.get("retry_after", 1.0))
                    logger.warning("[Discord] 速率限制，%ss 后重试", retry_after)
                    await asyncio.sleep(retry_after)
                    continue
                resp.raise_for_status()
                return True
            except Exception as e:
                if attempt == 2:
                    logger.error("[Discord] 发送消息失败: %s", e)
                else:
                    await asyncio.sleep(1)
        return False

    @staticmethod
    def _ensure_installed() -> None:
        missing = []
        try:
            import websockets  # noqa: F401
        except ImportError:
            missing.append("websockets>=11.0")
        try:
            import httpx  # noqa: F401
        except ImportError:
            missing.append("httpx>=0.24.0")
        if missing:
            raise ImportError(
                f"DiscordChannel 缺少依赖：{', '.join(missing)}\n"
                f"安装命令：pip install {' '.join(missing)}"
            )
