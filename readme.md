# AtlasHost Python Discord VPS Bot

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with DISCORD_TOKEN and GUILD_ID
python bot.py
```

## Commands (Server Only — DMs Blocked)

- `/create ram_gb:<1-64> storage_gb:<10-500> user:@member [name:...]` — Ubuntu-only Docker VPS with auto Ryzen 9 vCPU sizing.
- `/manage container:<name_or_id> action:<start|stop|restart|delete>` — Only manages containers labeled `io.atlashost.managed=true`.
