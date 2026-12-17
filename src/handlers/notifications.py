import discord
from datetime import datetime, timedelta
from src.config import DISCORD_SUPPORT_URL
from src.handlers.views import ActionButtons

async def send_user_warning(message, action, guild_name, db, guild_id, cooldown_minutes=5):
    user_id = str(message.author.id)
    last_notification = await db.get_last_notification_sent(guild_id, user_id)
    
    if last_notification:
        last_sent_time = datetime.fromisoformat(last_notification)
        time_since_last = datetime.now() - last_sent_time
        cooldown_duration = timedelta(minutes=cooldown_minutes)
        
        if time_since_last < cooldown_duration:
            return False
    
    try:
        warning_embed = discord.Embed(
            title="⚠️ Scam Image Detected",
            description="Your message contained an image flagged as a potential scam.",
            color=discord.Color.red()
        )
        warning_embed.add_field(
            name="Server",
            value=f"{guild_name}",
            inline=False
        )
        warning_embed.add_field(
            name="Action Taken",
            value=f"Your message has been {'deleted' if action != 'none' else 'reported to moderators'}.",
            inline=False
        )
        if action in ['mute', 'kick', 'ban']:
            warning_embed.add_field(
                name="Additional Action",
                value=f"You have been {action}ed from the server.",
                inline=False
            )
        
        warning_embed.add_field(
            name="⚠️ Account Compromised?",
            value=(
                f"If you didn't send this image, your account may be compromised.\n"
                f"[Click here to secure your account]({DISCORD_SUPPORT_URL})"
            ),
            inline=False
        )
        
        await db.update_last_notification_sent(guild_id, user_id)
        await message.author.send(embed=warning_embed)
        
        return True
    except discord.HTTPException as e:
        print(f"Could not DM {message.author.id}: {e.status} (error code: {e.code}): {e.text}")
        return False

async def send_report(bot, db, message, result, deleted=False, previous_detections=0):
    match = result['match']
    distance = result['distance']
    image_file = result['image_file']
    message_content = result['message_content']
    message_jump_url = result['message_jump_url']
    warning = result.get('warning', False)

    guild_id = str(message.guild.id)
    server_config = await db.get_server_config(guild_id)
    
    if not server_config or not server_config['report_channel_id']:
        return
    
    report_channel = bot.get_channel(int(server_config['report_channel_id']))
    if not report_channel:
        return
        
    if warning:
        title = "⚠️ Suspicious Image Warning"
        color = discord.Color.orange()
        footer = f"Hash: {match['hash']} (warning threshold)"
    else:
        title = "🚨 Scam Image Detected"
        color = discord.Color.red()
        footer = f"Hash: {match['hash']}"
    
    embed = discord.Embed(
        title=title,
        color=color,
        timestamp=discord.utils.utcnow()
    )
    
    embed.add_field(name="User", value=f"{message.author.mention}\n-# {message.author.id}", inline=True)
    
    if not warning and previous_detections > 0:
        plural = 's' if previous_detections > 1 else ''
        embed.add_field(
            name="User Reputation",
            value=f"⚠️ {previous_detections} previous detection{plural}",
            inline=True
        )
    else:
        embed.add_field(name="\u200b", value="\u200b", inline=True)
    
    embed.add_field(name="\u200b", value="\u200b", inline=True)
    
    embed.add_field(name="Channel", value=message.channel.mention, inline=True)
    embed.add_field(name="Hash Distance", value=f"{distance}", inline=True)
    embed.add_field(name="\u200b", value="\u200b", inline=True)
    
    if message_content:
        content_display = message_content[:1024]
        embed.add_field(name="Message Content", value=content_display, inline=True)
    
    if message.edited_at:
        embed.add_field(name="Message Edited", value=f"Original message sent <t:{int(message.created_at.timestamp())}:R>", inline=True)
    
    if description := match.get('description'):
        embed.add_field(name="Description", value=description, inline=False)
    
    if not deleted:
        embed.add_field(name="Message Link", value=f"[Go to message]({message_jump_url})", inline=False)
    
    embed.set_image(url=f"attachment://{image_file.filename}")
    embed.set_footer(text=footer)
    
    is_fp = await db.is_false_positive(guild_id, match['hash'])
    view = ActionButtons(message.author.id, message.guild.id, match['hash'], bot, db, is_false_positive=is_fp, member=message.author)
    
    try:
        await report_channel.send(embed=embed, file=image_file, view=view)
    except discord.Forbidden:
        # Channel deleted, or missing perms
        pass
