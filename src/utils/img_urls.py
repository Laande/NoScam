import re


def _get(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _is_image_attachment(att) -> bool:
    content_type = _get(att, 'content_type')
    filename = str(_get(att, 'filename') or '').lower()
    return bool(
        (content_type and str(content_type).startswith('image/'))
        or filename.endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp'))
    )


def extract_image_urls_from_message(message, *, attachments_only=False) -> list:
    image_urls = []

    message_sources = [message, *(_get(message, 'message_snapshots', []) or [])]
    for message_source in message_sources:
        for att in (_get(message_source, 'attachments', []) or []):
            url = _get(att, 'url') or _get(att, 'proxy_url')
            if url and _is_image_attachment(att):
                image_urls.append(url)

        if attachments_only:
            continue

        for embed in (_get(message_source, 'embeds', []) or []):
            embed_type = _get(embed, 'type')
            embed_url = _get(embed, 'url')
            if embed_type == 'image' and embed_url:
                image_urls.append(embed_url)
            image = _get(embed, 'image')
            image_url = _get(image, 'url') if image else None
            if image_url:
                image_urls.append(image_url)
            thumbnail = _get(embed, 'thumbnail')
            thumbnail_url = _get(thumbnail, 'url') if thumbnail else None
            if thumbnail_url:
                image_urls.append(thumbnail_url)

        content = _get(message_source, 'content')
        if not content:
            continue
        maybe_urls = re.findall(r'https?://[^\s)\]>]+', content)
        for url in maybe_urls:
            cleaned_url = url.rstrip('.,;:')
            if 'cdn.discordapp.com' in cleaned_url.lower():
                image_urls.append(cleaned_url)

    return image_urls