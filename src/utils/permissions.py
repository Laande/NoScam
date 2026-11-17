import re
from typing import Optional, Tuple

import discord

from src.config import HASH_PERMISSION_LEVELS

MENTION_RE = re.compile(r'^<@([!&]?)(\d+)>$')


def parse_hash_permission_target(value: str) -> Tuple[Optional[str], Optional[str]]:
    raw = (value or '').strip()

    match = MENTION_RE.match(raw)
    if match:
        return match.group(2), 'role' if match.group(1) == '&' else 'user'

    if raw.isdigit():
        return raw, None

    return None, None


async def resolve_hash_permission_target(guild, target_id: str, preferred_type: Optional[str] = None):
    try:
        snowflake = int(target_id)
    except ValueError:
        return None, None

    async def find_role():
        role = guild.get_role(snowflake)
        if role is not None:
            return role
        try:
            return next((r for r in await guild.fetch_roles() if r.id == snowflake), None)
        except (discord.Forbidden, discord.HTTPException):
            return None

    async def find_user():
        try:
            return await guild.fetch_member(snowflake)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return None

    resolvers = [('role', find_role), ('user', find_user)]
    if preferred_type == 'user':
        resolvers.reverse()

    for target_type, resolver in resolvers:
        resolved = await resolver()
        if resolved is not None:
            return target_type, resolved

    return None, None


async def get_hash_permission_level(db, guild_id: str, member) -> int:
    if member.guild_permissions.administrator:
        return HASH_PERMISSION_LEVELS['manage']

    permissions = await db.get_hash_permissions(guild_id)
    member_ids = {str(member.id)} | {str(role.id) for role in member.roles}

    return max(
        (HASH_PERMISSION_LEVELS.get(entry['level'], 0) for entry in permissions
         if entry['target_id'] in member_ids),
        default=0
    )
