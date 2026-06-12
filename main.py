import json
import os
from aiohttp import web
from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Context, Star, register
from astrbot.api.message_components import At, Plain
from astrbot.core.message.message_event_result import MessageChain
from astrbot.api import logger

DATA_FILE = os.path.join(os.path.dirname(__file__), "subscriptions.json")


@register("script_subscriber", "EternityTQ", "跨进程消息订阅与推送", "1.0.0")
class ScriptSubscriber(Star):
    def __init__(self, context: Context):
        super().__init__(context)
        # token -> [{"unified_msg_origin": str, "user_id": str}, ...]
        self.subs: dict = {}
        self._load()
        self._runner = None

    def _load(self):
        if os.path.exists(DATA_FILE):
            try:
                with open(DATA_FILE, "r", encoding="utf-8") as f:
                    self.subs = json.load(f)
            except Exception as e:
                logger.error(f"ScriptSubscriber: 加载订阅数据失败: {e}")

    def _save(self):
        try:
            with open(DATA_FILE, "w", encoding="utf-8") as f:
                json.dump(self.subs, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"ScriptSubscriber: 保存订阅数据失败: {e}")

    async def initialize(self):
        app = web.Application()
        app.router.add_post("/notify", self._handle_notify)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        await web.TCPSite(self._runner, "127.0.0.1", 6769).start()
        logger.info("ScriptSubscriber: HTTP 服务器已启动，监听 127.0.0.1:6769")

    async def _handle_notify(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
        except Exception:
            return web.Response(status=400, text="invalid JSON")

        token = str(data.get("token", ""))
        message = data.get("message", "")
        if not token or not message:
            return web.Response(status=400, text="missing token or message")

        entries = self.subs.get(token, [])
        if not entries:
            logger.warning(f"ScriptSubscriber: token={token} 无订阅者")
            return web.Response(status=404, text="no subscribers")

        for entry in entries:
            try:
                await self.context.send_message(
                    entry["unified_msg_origin"],
                    MessageChain([At(qq=entry["user_id"]), Plain(f" {message}")])
                )
            except Exception as e:
                logger.error(f"ScriptSubscriber: 推送失败 {entry}: {e}")

        logger.info(f"ScriptSubscriber: token={token} 已推送给 {len(entries)} 位订阅者")
        return web.Response(text="ok")

    @filter.command("ss")
    async def ss_cmd(self, event: AstrMessageEvent):
        """订阅/取消订阅脚本通知。用法: /ss sub <token> | /ss unsub [token]"""
        parts = event.message_str.strip().split()
        # parts[0]="/ss", parts[1]=子命令, parts[2]=token(可选)
        if len(parts) < 2:
            yield event.plain_result("用法:\n  /ss sub <token>\n  /ss unsub [token]")
            return

        subcmd = parts[1].lower()
        uid = event.get_sender_id()
        origin = event.unified_msg_origin

        if subcmd == "sub":
            if len(parts) < 3:
                yield event.plain_result("用法: /ss sub <token>")
                return
            token = parts[2]
            entries = self.subs.setdefault(token, [])
            if any(e["user_id"] == uid and e["unified_msg_origin"] == origin for e in entries):
                yield event.plain_result(f"你已订阅 token [{token}]，无需重复订阅")
                return
            entries.append({"unified_msg_origin": origin, "user_id": uid})
            self._save()
            yield event.plain_result(f"✅ 订阅成功！token: [{token}]")

        elif subcmd == "unsub":
            if len(parts) >= 3:
                # 取消指定 token
                token = parts[2]
                original = self.subs.get(token, [])
                new_list = [e for e in original if not (e["user_id"] == uid and e["unified_msg_origin"] == origin)]
                if len(new_list) == len(original):
                    yield event.plain_result(f"未找到你对 token [{token}] 的订阅")
                    return
                if new_list:
                    self.subs[token] = new_list
                else:
                    self.subs.pop(token)
                self._save()
                yield event.plain_result(f"✅ 已取消订阅 token [{token}]")
            else:
                # 取消该用户在当前会话的所有 token
                removed = []
                for token in list(self.subs.keys()):
                    before = len(self.subs[token])
                    self.subs[token] = [e for e in self.subs[token] if not (e["user_id"] == uid and e["unified_msg_origin"] == origin)]
                    if len(self.subs[token]) < before:
                        removed.append(token)
                    if not self.subs[token]:
                        self.subs.pop(token)
                self._save()
                if removed:
                    yield event.plain_result(f"✅ 已取消所有订阅：{', '.join(removed)}")
                else:
                    yield event.plain_result("你在当前会话没有任何订阅")

        else:
            yield event.plain_result("未知子命令，用法:\n  /ss sub <token>\n  /ss unsub [token]")

    async def terminate(self):
        if self._runner:
            await self._runner.cleanup()
            logger.info("ScriptSubscriber: HTTP 服务器已关闭")
