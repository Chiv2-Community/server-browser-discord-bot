import argparse
import logging
import re
import time
from contextlib import suppress

import discord
from discord.ext import tasks
from server_browser_client import AsyncClient
from server_browser_models.models import ServerListingItem, ServerListResponse

log = logging.getLogger(__name__)
PUBLIC = ":globe_with_meridians: "
PRIVATE = ":closed_lock_with_key: "
SERVER_ID = "Server ID: "


def server_embed(server: ServerListingItem) -> discord.Embed:
    prefix = PRIVATE if server.password_protected else PUBLIC
    title = (prefix + server.name)[:256]
    embed = discord.Embed(
        title=title,
        description=server.description[:4096],
        color=discord.Color.from_hsv(hash(title) % 360 / 360, 1, 1),
    )
    embed.add_field(name="Map", value=server.current_map[:256])
    embed.add_field(name="Players", value=f"{server.player_count} / {server.max_players}")
    mods = ", ".join(f"{m.name} {m.version}" for m in server.mods)
    if mods:
        embed.add_field(name="Mods", value=mods[:1024], inline=False)
    embed.set_footer(text=SERVER_ID + server.unique_id)
    return embed


class Listings:
    posts: dict[str | None, discord.Message] | None = None

    async def update(
        self, channel: discord.TextChannel, bot_id: int, listing: ServerListResponse
    ) -> None:
        # None identifies the timestamp. Only the newest post for each key survives.
        posts = self.posts
        obsolete = []
        if posts is None:
            posts = {}
            async for post in channel.history(limit=None):
                if post.author.id != bot_id:
                    continue
                key: str | None = None
                if not re.fullmatch(r"Last updated: <t:\d+:t>", post.content):
                    if len(post.embeds) != 1:
                        continue
                    embed = post.embeds[0]
                    if not (embed.title or "").startswith((PUBLIC, PRIVATE)):
                        continue
                    if [f.name for f in embed.fields[:2]] != ["Map", "Players"]:
                        continue
                    # Legacy posts have no footer and cannot match a live registration.
                    key = embed.footer.text or ""
                if key in posts:
                    obsolete.append(post)
                else:
                    posts[key] = post

        visible: dict[str | None, discord.Embed | None] = {
            SERVER_ID + server.unique_id: server_embed(server)
            for server in listing.servers
            if server.current_map != "Unknown"
        }
        visible[None] = None
        self.posts = posts
        obsolete.extend(posts.pop(k) for k in posts.keys() - visible.keys())
        for message in obsolete:
            try:
                with suppress(discord.NotFound):
                    await message.delete()
            except Exception:
                self.posts = None
                log.exception("Could not remove post %s", message.id)

        for key, body in visible.items():
            content = None if body else f"Last updated: <t:{int(time.time())}:t>"
            try:
                if key in posts:
                    with suppress(discord.NotFound):
                        posts[key] = await posts[key].edit(content=content, embed=body)
                        continue
                    del posts[key]
                if body is None:
                    posts[key] = await channel.send(content=content, silent=True)
                else:
                    posts[key] = await channel.send(embed=body, silent=True)
            except Exception:
                # Discord may have accepted a send before the connection failed.
                if key not in posts:
                    self.posts = None
                log.exception("Could not update post %s", key)


class BrowserClient(discord.Client):
    def __init__(self, channel_id: int, url: str, interval: int):
        super().__init__(intents=discord.Intents.default())
        self.channel_id = channel_id
        self.api = AsyncClient(url)
        self.listings = Listings()
        self.refresh.change_interval(seconds=interval)

    async def setup_hook(self) -> None:
        # on_ready can run more than once after gateway reconnects.
        self.refresh.start()

    async def close(self) -> None:
        self.refresh.cancel()
        await self.api.aclose()
        await super().close()

    @tasks.loop(seconds=5)
    async def refresh(self) -> None:
        await self.wait_until_ready()
        channel = self.get_channel(self.channel_id)
        if not isinstance(channel, discord.TextChannel) or self.user is None:
            log.error("Cannot access text channel %s", self.channel_id)
            return
        try:
            response = await self.api.get_servers()
            if not isinstance(response.body, ServerListResponse):
                log.warning("Server browser returned HTTP %s", response.status)
                return
            await self.listings.update(channel, self.user.id, response.body)
        except Exception:
            log.exception("Server list refresh failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--token", required=True)
    parser.add_argument("--channel", required=True, type=int)
    parser.add_argument("--api-host", default="servers.polehammer.net")
    parser.add_argument("--api-path", default="/api/v1/servers")
    parser.add_argument("--update-interval", type=int, default=5)
    args = parser.parse_args()
    if args.update_interval <= 0:
        parser.error("--update-interval must be positive")
    scheme = "https" if args.api_host == "servers.polehammer.net" else "http"
    if not args.api_path.endswith("/api/v1/servers"):
        parser.error("--api-path must end in /api/v1/servers")
    prefix = args.api_path.removesuffix("/api/v1/servers")
    BrowserClient(args.channel, f"{scheme}://{args.api_host}{prefix}", args.update_interval).run(
        args.token
    )
