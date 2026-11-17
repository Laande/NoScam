import discord
from discord import app_commands

from src.utils.permissions import parse_hash_permission_target, resolve_hash_permission_target

PERMISSION_LABELS = {
    'none': 'No hash permission (default)',
    'add': 'Add hashes only',
    'moderate': 'Remove hashes & manage false positives',
    'manage': 'Manage all hashes (add/remove/import/export/false positives)',
}


def setup_hash_permission_commands(tree, bot, db):
    @tree.command(name="hash_permission", description="Grant or revoke hash permissions for a user or role")
    @app_commands.describe(
        target="User/role mention or ID",
        level="Permission level to grant (None revokes it)"
    )
    @app_commands.choices(
        level=[
            app_commands.Choice(name=label, value=value)
            for value, label in PERMISSION_LABELS.items()
        ],
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def hash_permission(interaction: discord.Interaction, target: str, level: str):
        await interaction.response.defer(ephemeral=True)

        target_id, preferred_type = parse_hash_permission_target(target)
        if target_id is None:
            await interaction.followup.send(
                "❌ Invalid target. Provide a user/role mention (`<@123>` / `<@&123>`) or its ID.",
                ephemeral=True
            )
            return

        resolved_type, resolved = await resolve_hash_permission_target(
            interaction.guild, target_id, preferred_type
        )
        if resolved is None:
            await interaction.followup.send(
                "❌ Could not find that user or role in this server.",
                ephemeral=True
            )
            return

        guild_id = str(interaction.guild.id)
        changed = await db.set_hash_permission(guild_id, resolved_type, target_id, level)

        if level == 'none':
            message = (
                f"✅ Hash permission revoked for {resolved.mention}."
                if changed else f"ℹ️ {resolved.mention} had no hash permission."
            )
        else:
            message = f"✅ {resolved.mention} can now: **{PERMISSION_LABELS[level]}**."

        await interaction.followup.send(message, ephemeral=True)
