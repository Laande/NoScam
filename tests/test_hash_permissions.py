import asyncio

import discord
from discord import app_commands

from src.commands.hash_commands import setup_hash_commands
from src.core.database import Database
from src.utils.permissions import (
    get_hash_permission_level,
    parse_hash_permission_target,
    resolve_hash_permission_target,
)


class FakeRole:
    def __init__(self, role_id):
        self.id = role_id


class FakePermissions:
    def __init__(self, administrator=False):
        self.administrator = administrator


class FakeMember:
    def __init__(self, member_id, role_ids=(), administrator=False):
        self.id = member_id
        self.roles = [FakeRole(role_id) for role_id in role_ids]
        self.guild_permissions = FakePermissions(administrator)


class FakeDB:
    def __init__(self, permissions):
        self.permissions = permissions

    async def get_hash_permissions(self, guild_id):
        return self.permissions


class FakeGuild:
    def __init__(self, roles=(), members=()):
        self.roles = list(roles)
        self.members = list(members)

    def get_role(self, role_id):
        return next((role for role in self.roles if role.id == role_id), None)

    async def fetch_roles(self):
        return self.roles

    async def fetch_member(self, member_id):
        return next((member for member in self.members if member.id == member_id), None)


def test_parse_hash_permission_target():
    assert parse_hash_permission_target('<@123>') == ('123', 'user')
    assert parse_hash_permission_target('<@!123>') == ('123', 'user')
    assert parse_hash_permission_target('<@&456>') == ('456', 'role')
    assert parse_hash_permission_target('123') == ('123', None)
    assert parse_hash_permission_target('not-an-id') == (None, None)


def test_hash_permission_target_resolution_detects_type():
    guild = FakeGuild(roles=[FakeRole(506259127681548350)], members=[FakeMember(100)])

    target_id, preferred_type = parse_hash_permission_target('<@506259127681548350>')
    assert asyncio.run(resolve_hash_permission_target(guild, target_id, preferred_type))[0] == 'role'

    target_id, preferred_type = parse_hash_permission_target('<@&506259127681548350>')
    assert asyncio.run(resolve_hash_permission_target(guild, target_id, preferred_type))[0] == 'role'

    target_id, preferred_type = parse_hash_permission_target('100')
    assert asyncio.run(resolve_hash_permission_target(guild, target_id, preferred_type))[0] == 'user'

    target_id, preferred_type = parse_hash_permission_target('999')
    assert asyncio.run(resolve_hash_permission_target(guild, target_id, preferred_type)) == (None, None)


def test_hash_commands_are_hidden_without_manage_messages():
    async def scenario():
        client = discord.Client(intents=discord.Intents.default())
        tree = app_commands.CommandTree(client)
        setup_hash_commands(tree, client, None)

        for name in ('add_hash', 'remove_hash', 'false_positive', 'import_hashes', 'export_hashes'):
            assert tree.get_command(name).default_permissions == discord.Permissions(manage_messages=True)

    asyncio.run(scenario())


def test_hash_permission_level_resolution():
    db = FakeDB([
        {'target_type': 'user', 'target_id': '100', 'level': 'add'},
        {'target_type': 'role', 'target_id': '200', 'level': 'moderate'},
        {'target_type': 'role', 'target_id': '300', 'level': 'none'},
    ])

    assert asyncio.run(get_hash_permission_level(db, '1', FakeMember(999))) == 0
    assert asyncio.run(get_hash_permission_level(db, '1', FakeMember(100))) == 1
    assert asyncio.run(get_hash_permission_level(db, '1', FakeMember(999, [200]))) == 2
    assert asyncio.run(get_hash_permission_level(db, '1', FakeMember(100, [300]))) == 1
    assert asyncio.run(get_hash_permission_level(db, '1', FakeMember(999, administrator=True))) == 3


def test_hash_permissions_are_scoped_and_deleted_with_server_data(tmp_path):
    db = Database(str(tmp_path / 'permissions.db'))

    async def scenario():
        await db.init_database()
        await db.set_hash_permission('1', 'user', '100', 'add')
        await db.set_hash_permission('1', 'role', '200', 'manage')
        await db.set_hash_permission('2', 'user', '100', 'moderate')

        assert await db.get_hash_permission('1', 'user', '100') == 'add'
        assert len(await db.get_hash_permissions('1')) == 2
        assert await db.get_hash_permission('2', 'user', '100') == 'moderate'

        await db.set_hash_permission('1', 'user', '100', 'manage')
        assert await db.get_hash_permission('1', 'user', '100') == 'manage'

        assert await db.set_hash_permission('1', 'user', '100', 'none') is True
        assert await db.get_hash_permission('1', 'user', '100') == 'none'
        assert await db.set_hash_permission('1', 'user', '100', 'none') is False

        await db.delete_all_server_data('1')
        assert await db.get_hash_permissions('1') == []
        assert await db.get_hash_permissions('2') == [
            {'target_type': 'user', 'target_id': '100', 'level': 'moderate'}
        ]

    asyncio.run(scenario())
