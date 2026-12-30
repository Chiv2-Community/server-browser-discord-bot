from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

import discord

from server_browser_discord_bot.main import Listings, fetch_servers, server_embed


def server(key):
    return dict(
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
        await self.listings.update(self.channel, 1, {key: server(key) for key in keys})

    async def test_failed_edit_does_not_accumulate_old_registrations(self):
        await self.update("other", "old")
        other = self.listings.posts["other"]
        other.edit.side_effect = discord.Forbidden(
            Mock(status=403, reason="denied"), "denied"
        )
        with self.assertLogs(level="ERROR"):
            for key in ("new", "newer", "latest"):
                previous = next(
                    p for k, p in self.listings.posts.items() if k != "other"
                )
                await self.update("other", key)
                previous.delete.assert_awaited_once()
                self.assertEqual(set(self.listings.posts), {"other", key})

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
        self.listings.timestamp.edit.side_effect = missing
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
        posts = list(self.listings.posts.values())
        await self.update()
        for post in posts:
            post.delete.assert_awaited_once()
        self.assertFalse(self.listings.posts)

    @patch("server_browser_discord_bot.main.requests.get")
    def test_invalid_snapshot_does_not_become_empty_list(self, get):
        get.return_value.json.return_value = {"servers": {}}
        with self.assertRaises(ValueError):
            fetch_servers("https://example.test")
