import os
import re
import subprocess
from typing import Optional

import discord
from discord import app_commands
from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
GUILD_ID_RAW = os.getenv("GUILD_ID", "").strip()
UBUNTU_IMAGE = os.getenv("DOCKER_IMAGE", "ubuntu:24.04").strip() or "ubuntu:24.04"

if not DISCORD_TOKEN:
    raise RuntimeError("Missing DISCORD_TOKEN in environment or .env")

GUILD_ID: Optional[int] = int(GUILD_ID_RAW) if GUILD_ID_RAW.isdigit() else None


def get_auto_ryzen9_cores(ram_gb: int) -> int:
    """Auto Ryzen 9 vCPU allocation based on RAM tier."""
    if ram_gb >= 32:
        return 12
    if ram_gb >= 16:
        return 8
    if ram_gb >= 8:
        return 4
    return 2


def run_docker(args: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    """Execute a docker CLI command with error capture."""
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


class AtlasHostBot(discord.Client):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self) -> None:
        if GUILD_ID:
            guild = discord.Object(id=GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()


bot = AtlasHostBot()


@bot.event
async def on_ready() -> None:
    print(f"AtlasHost Python bot logged in as {bot.user} (guild_only=True)")


@bot.tree.command(
    name="create",
    description="Create an Ubuntu-only Docker VPS (auto Ryzen 9 profile, server only)",
)
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    ram_gb="RAM in GB (1-64)",
    storage_gb="Storage in GB (10-500)",
    user="VPS owner user",
    name="Optional custom container name",
)
async def create_vps(
    interaction: discord.Interaction,
    ram_gb: app_commands.Range[int, 1, 64],
    storage_gb: app_commands.Range[int, 10, 500],
    user: discord.Member,
    name: Optional[str] = None,
) -> None:
    if not interaction.guild:
        await interaction.response.send_message(
            "This command can only be used inside a Discord server, not in DMs.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)

    raw_name = name or f"ubuntu-{user.name}"
    container_name = re.sub(r"^-+|-+$", "", re.sub(r"[^a-z0-9-]", "-", raw_name.lower()))
    if not container_name:
        await interaction.followup.send("Invalid VPS container name.", ephemeral=True)
        return

    cpu_cores = get_auto_ryzen9_cores(ram_gb)

    try:
        inspect_img = run_docker(["image", "inspect", UBUNTU_IMAGE], timeout=15)
        if inspect_img.returncode != 0:
            pull_res = run_docker(["pull", UBUNTU_IMAGE], timeout=180)
            if pull_res.returncode != 0:
                await interaction.followup.send(
                    f"Failed to pull `{UBUNTU_IMAGE}`:\n```\n{pull_res.stderr[:1400]}\n```",
                    ephemeral=True,
                )
                return

        run_args = [
            "run",
            "-d",
            "--name",
            container_name,
            "--hostname",
            container_name,
            "--restart",
            "unless-stopped",
            "--memory",
            f"{ram_gb}g",
            "--cpus",
            str(cpu_cores),
            "--label",
            "io.atlashost.managed=true",
            "--label",
            "io.atlashost.os=ubuntu",
            "--label",
            "io.atlashost.cpu_profile=ryzen-9-auto",
            "--label",
            f"io.atlashost.storage_gb={storage_gb}",
            "--label",
            f"io.atlashost.owner={user.id}",
            UBUNTU_IMAGE,
            "sleep",
            "infinity",
        ]
        res = run_docker(run_args, timeout=60)
        if res.returncode != 0:
            await interaction.followup.send(
                f"Failed to create Ubuntu VPS:\n```\n{res.stderr[:1400]}\n```",
                ephemeral=True,
            )
            return

        container_id = res.stdout.strip()[:12]
        os_res = run_docker(
            ["exec", container_name, "sh", "-lc", '. /etc/os-release && echo "$PRETTY_NAME"'],
            timeout=15,
        )
        os_label = os_res.stdout.strip() or UBUNTU_IMAGE

        await interaction.followup.send(
            "\n".join(
                [
                    "Ubuntu VPS created (Server Only):",
                    f"• Name: `{container_name}`",
                    f"• ID: `{container_id}`",
                    f"• Owner: {user.mention}",
                    f"• OS: `{os_label}`",
                    f"• CPU: `Auto Ryzen 9 ({cpu_cores} vCPU)`",
                    f"• Specs: `{ram_gb}GB RAM` / `{storage_gb}GB Storage`",
                ]
            ),
            ephemeral=True,
        )
    except Exception as exc:
        await interaction.followup.send(
            f"Error creating VPS:\n```\n{str(exc)[:1400]}\n```",
            ephemeral=True,
        )


@bot.tree.command(
    name="manage",
    description="Start, stop, restart, or delete an AtlasHost Ubuntu VPS (server only)",
)
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    container="Container name or ID",
    action="Management action",
)
@app_commands.choices(
    action=[
        app_commands.Choice(name="start", value="start"),
        app_commands.Choice(name="stop", value="stop"),
        app_commands.Choice(name="restart", value="restart"),
        app_commands.Choice(name="delete", value="delete"),
    ]
)
async def manage_vps(
    interaction: discord.Interaction,
    container: str,
    action: app_commands.Choice[str],
) -> None:
    if not interaction.guild:
        await interaction.response.send_message(
            "This command can only be used inside a Discord server, not in DMs.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    target = container.strip()
    act = action.value

    try:
        label_res = run_docker(
            [
                "inspect",
                "--format",
                '{{ index .Config.Labels "io.atlashost.managed" }}',
                target,
            ],
            timeout=15,
        )
        if label_res.returncode != 0 or label_res.stdout.strip() != "true":
            await interaction.followup.send(
                f"Refused: `{target}` is not an AtlasHost-managed container.",
                ephemeral=True,
            )
            return

        cmd = ["rm", "-f", target] if act == "delete" else [act, target]
        res = run_docker(cmd, timeout=30)
        if res.returncode != 0:
            await interaction.followup.send(
                f"Manage failed for `{target}`:\n```\n{res.stderr[:1400]}\n```",
                ephemeral=True,
            )
            return

        msg = f"Deleted VPS `{target}`." if act == "delete" else f"Action `{act}` completed on VPS `{target}`."
        await interaction.followup.send(msg, ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(
            f"Error managing VPS:\n```\n{str(exc)[:1400]}\n```",
            ephemeral=True,
        )


if __name__ == "__main__":
    bot.run(DISCORD_TOKEN)
