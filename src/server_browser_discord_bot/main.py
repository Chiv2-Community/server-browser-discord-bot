import argparse
import asyncio
import colorsys
import logging
import re
import time

import discord
import requests
from discord.ext import tasks

log = logging.getLogger(__name__)
PUBLIC = ":globe_with_meridians: "
PRIVATE = ":closed_lock_with_key: "
SERVER_ID = "Server ID: "


def fetch_servers(url: str) -> dict[str, dict]:
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    servers = response.json()["servers"]
    if not isinstance(servers, list):
        raise ValueError("Missing server list")
    return {server["unique_id"]: server for server in servers}


def server_embed(server: dict) -> discord.Embed:
    prefix = PRIVATE if server.get("password_protected") else PUBLIC
    title = (prefix + server["name"])[:256]
    rgb = colorsys.hsv_to_rgb(hash(title) % 360 / 360, 1, 1)
    embed = discord.Embed(
        title=title,
        description=server["description"][:4096],
        color=discord.Color.from_rgb(*(int(c * 255) for c in rgb)),
    )
    embed.add_field(name="Map", value=server["current_map"][:256])
    embed.add_field(
        name="Players", value=f"{server['player_count']} / {server['max_players']}"
    )
    mods = ", ".join(f"{m['name']} {m['version']}" for m in server.get("mods", []))
    if mods:
        embed.add_field(name="Mods", value=mods[:1024], inline=False)
    embed.set_footer(text=SERVER_ID + server["unique_id"])
    return embed


class Listings:
    def __init__(self) -> None:
        self.posts: dict[str, discord.Message] = {}
        self.timestamp: discord.Message | None = None
        self.rescan = True

    async def recover(self, channel: discord.TextChannel, bot_id: int) -> None:
        # Newest first. Finish reading history before removing any duplicates.
        posts: dict[str, discord.Message] = {}
        timestamp = None
        obsolete = []
        async for message in channel.history(limit=None):
            if message.author.id != bot_id:
                continue
            if re.fullmatch(r"Last updated: <t:\d+:t>", message.content):
                if timestamp is None:
                    timestamp = message
                else:
                    obsolete.append(message)
            elif len(message.embeds) == 1:
                embed = message.embeds[0]
                footer = embed.footer.text or ""
                if footer.startswith(SERVER_ID):
                    key = footer.removeprefix(SERVER_ID)
                    if key in posts:
                        obsolete.append(message)
                    else:
                        posts[key] = message
                elif (embed.title or "").startswith((PUBLIC, PRIVATE)) and [
                    field.name for field in embed.fields[:2]
                ] == ["Map", "Players"]:
                    # Older releases did not store a registration ID.
                    obsolete.append(message)
        self.rescan = False
        for message in obsolete:
            try:
                await self.delete(message)
            except discord.HTTPException:
                self.rescan = True
                log.exception("Could not remove duplicate post %s", message.id)
        self.posts = posts
        self.timestamp = timestamp

    @staticmethod
    async def delete(message: discord.Message) -> None:
        try:
            await message.delete()
        except discord.NotFound:
            pass

    async def update(
        self, channel: discord.TextChannel, bot_id: int, servers: dict[str, dict]
    ) -> None:
        if self.rescan:
            await self.recover(channel, bot_id)

        visible = {
            key: server
            for key, server in servers.items()
            if server.get("current_map") != "Unknown"
        }
        for key in self.posts.keys() - visible.keys():
            try:
                await self.delete(self.posts[key])
                del self.posts[key]
            except discord.HTTPException:
                log.exception("Could not remove expired registration %s", key)

        for key, server in visible.items():
            try:
                embed = server_embed(server)
                if key in self.posts:
                    try:
                        self.posts[key] = await self.posts[key].edit(embed=embed)
                        continue
                    except discord.NotFound:
                        del self.posts[key]
                # A lost response can mean Discord accepted the post. Recover
                # from history before attempting another send for this ID.
                try:
                    self.posts[key] = await channel.send(embed=embed, silent=True)
                except Exception:
                    self.rescan = True
                    raise
            except (KeyError, TypeError, ValueError, discord.HTTPException, OSError):
                log.exception("Could not update registration %s", key)

        content = f"Last updated: <t:{int(time.time())}:t>"
        if self.timestamp is not None:
            try:
                self.timestamp = await self.timestamp.edit(content=content)
                return
            except discord.NotFound:
                self.timestamp = None
        try:
            self.timestamp = await channel.send(content=content, silent=True)
        except Exception:
            self.rescan = True
            raise


class BrowserClient(discord.Client):
    def __init__(self, channel_id: int, url: str, interval: int):
        super().__init__(intents=discord.Intents.default())
        self.channel_id = channel_id
        self.url = url
        self.listings = Listings()
        self.refresh.change_interval(seconds=interval)

    async def setup_hook(self) -> None:
        # on_ready can run more than once after gateway reconnects.
        self.refresh.start()

    @tasks.loop(seconds=5)
    async def refresh(self) -> None:
        await self.wait_until_ready()
        channel = self.get_channel(self.channel_id)
        if not isinstance(channel, discord.TextChannel) or self.user is None:
            log.error("Cannot access text channel %s", self.channel_id)
            return
        try:
            servers = await asyncio.to_thread(fetch_servers, self.url)
            await self.listings.update(channel, self.user.id, servers)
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
    BrowserClient(
        args.channel, f"{scheme}://{args.api_host}{args.api_path}", args.update_interval
    ).run(args.token)
