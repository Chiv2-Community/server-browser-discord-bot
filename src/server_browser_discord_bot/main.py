import argparse
import colorsys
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
    rgb = colorsys.hsv_to_rgb(hash(title) % 360 / 360, 1, 1)
    embed = discord.Embed(
        title=title,
        description=server.description[:4096],
        color=discord.Color.from_rgb(*(int(c * 255) for c in rgb)),
    )
    embed.add_field(name="Map", value=server.current_map[:256])
    embed.add_field(name="Players", value=f"{server.player_count} / {server.max_players}")
    mods = ", ".join(f"{m.name} {m.version}" for m in server.mods)
    if mods:
        embed.add_field(name="Mods", value=mods[:1024], inline=False)
    embed.set_footer(text=SERVER_ID + server.unique_id)
    return embed


class Listings:
    def __init__(self) -> None:
        self.posts: dict[str | None, discord.Message] = {}
        self.obsolete: list[discord.Message] = []
        self.rescan = True

    async def recover(self, channel: discord.TextChannel, bot_id: int) -> None:
        # Newest first. Finish reading history before removing any duplicates.
        posts: dict[str | None, discord.Message] = {}
        obsolete = []
        async for message in channel.history(limit=None):
            if message.author.id != bot_id:
                continue
            key: str | None
            if re.fullmatch(r"Last updated: <t:\d+:t>", message.content):
                key = None
            elif len(message.embeds) == 1:
                embed = message.embeds[0]
                footer = embed.footer.text or ""
                if footer.startswith(SERVER_ID):
                    key = footer.removeprefix(SERVER_ID)
                elif (embed.title or "").startswith((PUBLIC, PRIVATE)) and [
                    field.name for field in embed.fields[:2]
                ] == ["Map", "Players"]:
                    # Older releases did not store a registration ID.
                    obsolete.append(message)
                    continue
                else:
                    continue
            else:
                continue
            if key in posts:
                obsolete.append(message)
            else:
                posts[key] = message
        self.posts = posts
        self.obsolete = obsolete
        self.rescan = False

    async def update(
        self, channel: discord.TextChannel, bot_id: int, listing: ServerListResponse
    ) -> None:
        if self.rescan:
            await self.recover(channel, bot_id)

        # None identifies the channel's single timestamp message.
        visible: dict[str | None, discord.Embed | None] = {
            server.unique_id: server_embed(server)
            for server in listing.servers
            if server.current_map != "Unknown"
        }
        visible[None] = None
        self.obsolete.extend(self.posts.pop(k) for k in self.posts.keys() - visible.keys())
        pending, self.obsolete = self.obsolete, []
        for message in pending:
            try:
                with suppress(discord.NotFound):
                    await message.delete()
            except (discord.HTTPException, OSError):
                self.obsolete.append(message)
                log.exception("Could not remove post %s", message.id)

        for key, embed in visible.items():
            content = None if embed else f"Last updated: <t:{int(time.time())}:t>"
            try:
                if key in self.posts:
                    with suppress(discord.NotFound):
                        self.posts[key] = await self.posts[key].edit(content=content, embed=embed)
                        continue
                    del self.posts[key]
                if embed is None:
                    self.posts[key] = await channel.send(content=content, silent=True)
                else:
                    self.posts[key] = await channel.send(embed=embed, silent=True)
            except Exception:
                # Discord may have accepted a send before the connection failed.
                if key not in self.posts:
                    self.rescan = True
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
