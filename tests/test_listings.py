from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, Mock

import discord

from server_browser_discord_bot.main import Listings, server_embed


def server(key):
    return SimpleNamespace(unique_id=key, name="Ranked duels", current_map="FFA", mods=[],
                           description="", password_protected=False, player_count=1, max_players=32)


def message(embed=None, content="", author=1, **kwargs):
    post = Mock(embeds=[embed] if embed else [], content=content or "", edit=AsyncMock(), delete=AsyncMock())
    post.author.id = author
    post.edit.return_value = post
    return post


class ListingsTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.listings = Listings()
        self.channel = MagicMock(send=AsyncMock(side_effect=message))
        self.history = self.channel.history.return_value

    async def update(self, *keys):
        await self.listings.update(self.channel, 1, Mock(servers=list(map(server, keys))))

    async def test_failed_edit_does_not_block_cleanup(self):
        broken, expired = [message(server_embed(server(k))) for k in ("other", "old")]
        self.history.__aiter__.return_value = [broken, expired]
        broken.edit.side_effect = discord.Forbidden(Mock(status=403, reason="denied"), "denied")
        with self.assertLogs(level="ERROR"):
            await self.update("other", "new")
        expired.delete.assert_awaited_once()
        self.assertEqual(self.channel.send.await_count, 2)  # New listing and timestamp.

    async def test_recover_duplicates_legacy_and_unrelated_messages(self):
        embed = server_embed(server("live"))
        newest, duplicate = message(embed), message(embed)
        legacy = message(server_embed(server("old")).remove_footer())
        user, unrelated = message(embed, author=2), message(content="Notes")
        self.history.__aiter__.return_value = [newest, duplicate, legacy, user, unrelated]
        await self.update("live")
        newest.edit.assert_awaited_once()
        duplicate.delete.assert_awaited_once()
        legacy.delete.assert_awaited_once()
        for post in (newest, user, unrelated):
            post.delete.assert_not_awaited()

    async def test_deleted_post_is_recreated_once(self):
        post = message(server_embed(server("live")))
        self.history.__aiter__.return_value = [post]
        post.edit.side_effect = discord.NotFound(Mock(status=404, reason="missing"), "missing")
        await self.update("live")
        await self.update("live")
        self.assertEqual(self.channel.send.await_count, 2)

    async def test_lost_send_response_recovers_existing_post(self):
        self.channel.send.side_effect = [TimeoutError(), message(content="Last updated: <t:1:t>")]
        with self.assertLogs(level="ERROR"):
            await self.update("live")
        post = message(server_embed(server("live")))
        self.history.__aiter__.return_value = [post, message(content="Last updated: <t:1:t>")]
        await self.update("live")
        post.edit.assert_awaited_once()
        self.assertEqual(self.channel.send.await_count, 2)

    async def test_empty_snapshot_removes_expired_posts(self):
        post = message(server_embed(server("old")))
        self.history.__aiter__.return_value = [post]
        await self.update()
        post.delete.assert_awaited_once()

    async def test_retry_failed_deletion(self):
        old, other = [message(server_embed(server(k))) for k in ("old", "other")]
        self.history.__aiter__.return_value = [old, other]
        old.delete.side_effect = [TimeoutError(), None]
        with self.assertLogs(level="ERROR"):
            await self.update()
        other.delete.assert_awaited_once()
        self.history.__aiter__.return_value = [old, message(content="Last updated: <t:1:t>")]
        await self.update()
        self.assertEqual(old.delete.await_count, 2)
