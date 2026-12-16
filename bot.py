import discord
from discord import app_commands
import aiohttp
import os
import asyncio
from dotenv import load_dotenv

from src.core.database import Database
from src.handlers.detection import check_images_for_scam, process_detection_queue, detection_queue
from src.handlers.notifications import send_user_warning, send_scam_report, send_warning_report
from src.handlers.moderation import perform_auto_action, send_delete_permission_warning
from src.commands.hash_commands import setup_hash_commands
from src.commands.hash_permission_commands import setup_hash_permission_commands
from src.commands.config_commands import setup_config_commands
from src.commands.help_commands import setup_help_commands
from src.utils.messages import get_welcome_embed, get_setup_required_embed
from src.utils.img_urls import extract_image_urls_from_message
from src.config import DEFAULT_ACTION

from web_stuff.web_dashboard import init_dashboard, start_dashboard


load_dotenv()

intents = discord.Intents.default()
intents.message_content = True

class Bot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self.session = None
        self.db = Database()
        self.queue_processor_task = None
        self.status_task = None
        self.server_config_cache = {}
        self.cache_ttl = 300
    
    def invalidate_config_cache(self, guild_id: str):
        if guild_id in self.server_config_cache:
            del self.server_config_cache[guild_id]
    
    async def setup_hook(self):
        await self.db.init_database()
        self.session = aiohttp.ClientSession()
        self.queue_processor_task = asyncio.create_task(process_detection_queue(self.db))
        self.status_task = asyncio.create_task(self.update_presence_loop())
        
        setup_hash_commands(self.tree, self, self.db)
        setup_hash_permission_commands(self.tree, self, self.db)
        setup_config_commands(self.tree, self, self.db)
        setup_help_commands(self.tree, self, self.db)
    
    async def update_presence_loop(self):
        await self.wait_until_ready()
        while not self.is_closed():
            stats = await self.db.get_global_detection_stats(bot.guilds)
            activity = discord.Activity(
                type=discord.ActivityType.watching,
                name=f"{format_number(stats['total_messages'])} msg deleted across {format_number(stats['total_members'])} members"
            )
            await self.change_presence(activity=activity)
            await asyncio.sleep(3600)
        
    async def close(self):
        if self.session:
            await self.session.close()
        if self.queue_processor_task:
            self.queue_processor_task.cancel()
        if self.status_task:
            self.status_task.cancel()
        await super().close()

bot = Bot()

@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.TransformerError):
        message = f"❌ Could not resolve `{error.value}`. Make sure the user or channel exists and is accessible in this server."
    elif isinstance(error, app_commands.CheckFailure):
        message = "❌ You do not have permission to use this command here."
    elif (
        isinstance(error, app_commands.CommandInvokeError)
        and isinstance(error.original, AttributeError)
        and "'NoneType' object has no attribute" in str(error.original)
    ):
        message = "❌ This command can only be used in a server."
    else:
        command_name = interaction.command.name if interaction.command else "unknown"
        print(f"Error in command /{command_name}: {error!r}")
        message = "❌ An unexpected error occurred while running this command."

    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        pass

@bot.event
async def on_ready():
    await bot.tree.sync()
    print(f'Bot connected as {bot.user}')
    
    await sync_server_statuses()

def format_number(num):
    if num >= 1_000_000:
        return f"{num / 1_000_000:.1f}m".rstrip('0').rstrip('.')
    if num >= 1_000:
        return f"{num / 1_000:.1f}k".rstrip('0').rstrip('.')
    return str(num)

async def sync_server_statuses():
    current_guild_ids = {str(guild.id) for guild in bot.guilds}
    
    async with bot.db.get_connection() as conn:
        async with conn.execute('SELECT guild_id FROM server_config WHERE active = 1') as cursor:
            active_guild_ids = {row[0] for row in await cursor.fetchall()}
    
    to_deactivate = active_guild_ids - current_guild_ids
    for guild_id in to_deactivate:
        await bot.db.set_server_active(guild_id, False)
        print(f"Marqué serveur {guild_id} comme inactif")
    
    for guild_id in current_guild_ids:
        await bot.db.set_server_active(guild_id, True)

@bot.event
async def on_guild_join(guild):
    try:
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            guild.me: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                embed_links=True,
                attach_files=True,
                read_message_history=True
            )
        }
        
        for role in guild.roles:
            if role.permissions.moderate_members or role.permissions.manage_messages:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=False,
                    read_message_history=True
                )
        
        channel = await guild.create_text_channel(
            name='scam-reports',
            topic='Automatic scam image detection reports',
            reason='Scam Detector Bot setup',
            overwrites=overwrites
        )
        
        guild_id = str(guild.id)
        await bot.db.set_report_channel(guild_id, str(channel.id))
        await bot.db.set_server_active(guild_id, True)
        
        embed = get_welcome_embed()
        await channel.send(embed=embed)
        
    except discord.Forbidden:
        try:
            owner = guild.owner
            if owner:
                embed = get_setup_required_embed()
                await owner.send(embed=embed)
        except Exception as e:
            print(f'Could not send setup message to owner: {e}')
    except Exception as e:
        print(f'Error creating channel in {guild.name}: {e}')

async def get_cached_config(guild_id: str):
    current_time = asyncio.get_event_loop().time()
    
    if guild_id in bot.server_config_cache:
        cached_data, timestamp = bot.server_config_cache[guild_id]
        if current_time - timestamp < bot.cache_ttl:
            return cached_data
    
    config = await bot.db.get_server_config(guild_id)
    bot.server_config_cache[guild_id] = (config, current_time)
    return config

async def scan_message(message):
    if not message.guild:
        return
    
    if (
        not message.attachments
        and not message.embeds
        and not message.message_snapshots
    ):
        return
    
    guild_id = str(message.guild.id)
    server_config = await get_cached_config(guild_id)
    
    if not server_config:
        print(f"No server config found for guild {guild_id}.")
        return
    
    channel_id = str(message.channel.id)
    if channel_id in (server_config.get('blacklist_channel_id'), server_config.get('report_channel_id')):
        return
    
    if message.author.bot:
        scan_bots = server_config.get('scan_bot_messages', 0) == 1
        if not scan_bots:
            return
    
    image_urls = extract_image_urls_from_message(message)
    if not image_urls:
        return
    
    result = None
    async for detection in check_images_for_scam(message, image_urls, bot.session, bot.db):
        if detection.get('detected'):
            result = detection
            break
        if detection.get('warning') and result is None:
            result = detection

    if result and result.get('detected'):
        user_id = str(message.author.id)
        server_config = await get_cached_config(guild_id)
        action = server_config['default_action'] if server_config and server_config['default_action'] else DEFAULT_ACTION
        
        if action != 'none':
            try:
                await message.delete()
            except discord.Forbidden as e:
                try:
                    await send_delete_permission_warning(bot, bot.db, message.guild)
                except Exception as warning_error:
                    pass
            except Exception:
                pass

        asyncio.create_task(send_user_warning(message, action, message.guild.name, bot.db, guild_id, cooldown_minutes=5))
        asyncio.create_task(perform_auto_action(message.author, action, guild=message.guild, bot=bot, db=bot.db))
        
        asyncio.create_task(send_scam_report(
            bot,
            bot.db,
            message,
            result['match'],
            result['distance'],
            result['image_file'],
            result['message_content'],
            result['message_jump_url']
        ))
        
        await detection_queue.put({
            'guild_id': guild_id,
            'user_id': user_id,
            'hash': result['match']['hash']
        })
    elif result and result.get('warning'):
        asyncio.create_task(send_warning_report(
            bot,
            bot.db,
            message,
            result['match'],
            result['distance'],
            result['image_file'],
            result['message_content'],
            result['message_jump_url']
        ))


@bot.event
async def on_message(message):
    await scan_message(message)


@bot.event
async def on_raw_message_edit(payload: discord.RawMessageUpdateEvent):
    guild_id = payload.guild_id
    if guild_id is None:
        return

    server_config = await get_cached_config(str(guild_id))
    if not server_config or server_config.get('scan_message_updates', 0) != 1:
        return

    data = payload.data
    if 'attachments' not in data:
        return

    after_urls = set(extract_image_urls_from_message(data, attachments_only=True))
    if payload.cached_message is not None:
        before_urls = set(extract_image_urls_from_message(payload.cached_message, attachments_only=True))
        if not (after_urls - before_urls):
            return
    else:
        if not after_urls:
            return

    channel = bot.get_channel(payload.channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(payload.channel_id)
        except Exception:
            return

    try:
        message = await channel.fetch_message(payload.message_id)
    except Exception:
        return

    await scan_message(message)


@bot.event
async def on_guild_remove(guild):
    guild_id = str(guild.id)
    await bot.db.set_server_active(guild_id, False)
    bot.invalidate_config_cache(guild_id)


if __name__ == '__main__':
    token = os.getenv('DISCORD_TOKEN')
    if not token:
        print("ERROR: DISCORD_TOKEN environment variable not set")
        exit(1)
    
    start_web_dashboard = os.getenv('START_DASHBOARD', 'false').lower() == 'true'
    
    if start_web_dashboard:
        try:
            init_dashboard(bot)
            start_dashboard("0.0.0.0")
        except Exception as e:
            print(f"Warning: Could not start web dashboard: {e}")
    
    bot.run(token)
