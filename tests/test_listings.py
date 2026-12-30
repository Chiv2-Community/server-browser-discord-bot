from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock

import discord
from server_browser_models.models import Chivalry2Ports, ServerListResponse, ServerResponse

from server_browser_discord_bot.main import Listings, server_embed


def server(key):
    return ServerResponse(
        ports=Chivalry2Ports(game=7777, ping=3075, a2s=7071),
        last_heartbeat=1.0,
        is_verified=False,
        password_protected=False,
        mods=[],
        unique_id=key,
        name="Ranked duels",
        current_map="FFA",
        player_count=1,
        max_players=32,
        description="Test",
    )


def message(embed=None, content="", author=1):
    post = Mock(
        content=content,
        embeds=[embed] if embed else [],
        edit=AsyncMock(),
        delete=AsyncMock(),
    )
    post.author.id = author
    post.edit.return_value = post
    return post


class ListingsTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.listings = Listings()
        self.history = []

        async def history(limit):
            for post in self.history.copy():
                yield post

        async def send(**kwargs):
            post = message(kwargs.get("embed"), kwargs.get("content", ""))
            self.history.insert(0, post)
            return post

        self.channel = Mock(history=history, send=AsyncMock(side_effect=send))

    async def update(self, *keys):
        listing = ServerListResponse(servers=[server(key) for key in keys])
        await self.listings.update(self.channel, 1, listing)

    async def test_failed_edit_does_not_accumulate_old_registrations(self):
        await self.update("other", "old")
        other = self.listings.posts["other"]
        other.edit.side_effect = discord.Forbidden(Mock(status=403, reason="denied"), "denied")
        with self.assertLogs(level="ERROR"):
            for old, key in (("old", "new"), ("new", "latest")):
                previous = self.listings.posts[old]
                await self.update("other", key)
                previous.delete.assert_awaited_once()
                self.assertEqual(set(self.listings.posts), {"other", key, None})

    async def test_recover_duplicates_legacy_and_unrelated_messages(self):
        embed = server_embed(server("live"))
        newest, duplicate = message(embed), message(embed)
        legacy = message(server_embed(server("old")).remove_footer())
        user, unrelated = message(embed, author=2), message(content="Notes")
        self.history = [newest, duplicate, legacy, user, unrelated]
        await self.update("live")
        newest.edit.assert_awaited_once()
        duplicate.delete.assert_awaited_once()
        legacy.delete.assert_awaited_once()
        for post in (newest, user, unrelated):
            post.delete.assert_not_awaited()

    async def test_deleted_posts_are_recreated_once(self):
        await self.update("live")
        missing = discord.NotFound(Mock(status=404, reason="missing"), "missing")
        self.listings.posts["live"].edit.side_effect = missing
        self.listings.posts[None].edit.side_effect = missing
        await self.update("live")
        await self.update("live")
        self.assertEqual(self.channel.send.await_count, 4)

    async def test_lost_send_response_recovers_existing_post(self):
        await self.update()
        post = message(server_embed(server("live")))
        self.channel.send.side_effect = TimeoutError()
        with self.assertLogs(level="ERROR"):
            await self.update("live")
        self.history.insert(0, post)
        await self.update("live")
        self.assertIs(self.listings.posts["live"], post)
        self.assertEqual(self.channel.send.await_count, 2)

    async def test_empty_snapshot_removes_all_listings(self):
        await self.update("one", "two")
        posts = [self.listings.posts[key] for key in ("one", "two")]
        await self.update()
        for post in posts:
            post.delete.assert_awaited_once()
        self.assertEqual(set(self.listings.posts), {None})

    async def test_failed_deletion_is_retried_without_blocking_replacement(self):
        await self.update("old")
        old = self.listings.posts["old"]
        old.delete.side_effect = [TimeoutError(), None]
        with self.assertLogs(level="ERROR"):
            await self.update("new")
        self.assertIn("new", self.listings.posts)
        await self.update("new")
        self.assertEqual(old.delete.await_count, 2)
