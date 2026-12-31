"""디스코드가 로그인을 막아도(429) 봇이 포기하지 않고 다시 로그인하는지 확인한다.

디스코드 대신 이 컴퓨터에 띄운 작은 서버로 실제 HTTP 요청을 보낸다.
"""
import asyncio
import json
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("DISCORD_TOKEN", "dummy-token")

import discord  # noqa: E402
from aiohttp import web  # noqa: E402

import momo_app as B  # noqa: E402



def reply(data, status=200):
    # discord.py 는 Content-Type 이 정확히 application/json 일 때만 JSON 으로 읽는다
    return web.Response(body=json.dumps(data).encode(), status=status, headers={"Content-Type": "application/json"})


USER = {"id": "1", "username": "bot", "discriminator": "0", "avatar": None, "bot": True}


class LoginRetryTest(unittest.TestCase):
    def start(self, statuses):
        """로그인 요청에 statuses 를 차례로 답한다. (연결까지 갔는지, 기다린 시간들, 오류)를 돌려준다."""
        waits, connected = [], []
        real_sleep = asyncio.sleep

        async def me(request):
            status = statuses.pop(0)
            return reply(USER if status == 200 else {"message": "blocked", "code": 0}, status)

        async def application(request):
            return reply({"id": "1", "name": "bot", "description": "", "icon": None, "bot_public": True,
                          "bot_require_code_grant": False, "verify_key": "", "flags": 0,
                          "owner": USER, "team": None})

        async def sleep(seconds):
            waits.append(seconds)
            await real_sleep(0)

        async def main():
            app = web.Application()
            app.router.add_get("/users/@me", me)
            app.router.add_get("/oauth2/applications/@me", application)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            client = discord.Client(intents=discord.Intents.none())

            async def connect():
                connected.append(True)
            client.connect = connect
            try:
                with patch.object(discord.http.Route, "BASE", f"http://127.0.0.1:{port}"), \
                        patch.object(B.asyncio, "sleep", sleep):
                    await B.start_bot(client, "token")
            finally:
                await runner.cleanup()

        error = None
        try:
            asyncio.run(main())
        except Exception as exc:
            error = exc
        return bool(connected), waits, error

    def test_waits_longer_each_time_until_unblocked(self):
        connected, waits, error = self.start([429, 429, 429, 200])
        self.assertIsNone(error)
        self.assertTrue(connected)
        self.assertEqual([w for w in waits if w >= 60], [60, 120, 240])

    def test_wrong_token_stops_right_away(self):
        connected, waits, error = self.start([401])
        self.assertIsInstance(error, discord.LoginFailure)
        self.assertFalse(connected)
        self.assertEqual([w for w in waits if w >= 60], [])


if __name__ == "__main__":
    unittest.main()
