# server-browser-discord-bot
Posts one Discord message per live server registration and a refresh timestamp.

Run one instance per channel. The bot needs View Channel, Read Message History,
Send Messages, and Embed Links. On startup it reads the channel history, reuses
its posts by server ID, and removes its duplicate and expired listings. Older
listings without IDs are replaced on the first successful refresh. Other users'
messages are preserved.

The bot uses the [published Python client and models](https://github.com/Chiv2-Community/C2ServerBrowserBackend/releases/tag/v1.2.3)
for `GET /api/v1/servers`. For a reverse proxy, `--api-path` may include a
prefix, for example `/browser/api/v1/servers`.

## Running

run with docker:
```
docker run -it -d jacoby6000/chivalry2-unofficial-server-browser-discord-bot:latest \
  --token $YOUR_BOT_TOKEN \
  --channel $YOUR_CHANNEL_ID
```

Add to your server by following discord's instructions for creating a bot. It needs permission to read and send messages.
