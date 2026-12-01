"""Fan out using EXISTING Telegram secret and EXISTING scheduled market job.

No new Action, cron or GitHub secret is required. The Node host uses
Telegram getMe/getChatMember to authenticate this bot token; it is never
committed or printed. Transport MUST be HTTPS.
"""
from __future__ import annotations
import logging
import os
import time
import requests

LOG = logging.getLogger(__name__)
API = os.environ.get('CT_CHANNELS_API_BASE', 'https://currencytel.ir').rstrip('/')
TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN') or os.environ.get('BOT_TOKEN') or ''


def _server(method, suffix, slot=None, payload=None):
    if not TOKEN:
        raise RuntimeError('Existing Telegram bot token missing on GitHub runner')
    if not API.startswith('https://'):
        raise RuntimeError('Service endpoint must use HTTPS')
    try:
        response = requests.request(method, f'{API}/__ct/channel-bot/{suffix}',
            params={'slot': slot} if slot else None,
            headers={'Authorization': f'Bearer {TOKEN}', 'Accept': 'application/json'},
            json=payload, timeout=(5, 15), allow_redirects=False)
        if response.status_code != 200:
            raise RuntimeError(f'CurrencyTel service API returned HTTP {response.status_code}')
        data = response.json()
        if not isinstance(data, dict) or data.get('ok') is not True:
            raise RuntimeError('CurrencyTel service returned an unexpected response')
        return data
    except requests.RequestException as exc:
        # Never log Authorization headers or URLs containing the bot token.
        raise RuntimeError(f'Service connection failed: {type(exc).__name__}') from None


def _telegram(method, payload):
    try:
        response = requests.post(f'https://api.telegram.org/bot{TOKEN}/{method}',
            json=payload, timeout=(5, 14), allow_redirects=False)
        result = response.json()
        if response.status_code != 200 or result.get('ok') is not True:
            return None
        return result.get('result')
    except (ValueError, requests.RequestException):
        return None


def _verify_pending_channel_owners(slot):
    """Owner controls channel description; bot must have posting rights.
    Only on existing market publication ticks; no extra scheduler created.
    """
    me = _telegram('getMe', {})
    if not isinstance(me, dict) or not me.get('id'):
        LOG.warning('Telegram profile unavailable; channel verification deferred')
        return
    try:
        _server('POST', 'ping', payload={})
        items = _server('GET', 'verifications').get('verifications', [])
    except (ValueError, RuntimeError) as exc:
        LOG.warning('Channel verification queue unavailable: %s', exc)
        return
    if not isinstance(items, list):
        return
    for item in items[:40]:
        if not isinstance(item, dict):
            continue
        channel = item.get('target')
        code = item.get('challenge')
        user_id = item.get('userId')
        if not isinstance(channel, str) or not isinstance(code, str):
            continue
        details = _telegram('getChat', {'chat_id': channel})
        admin = None
        if isinstance(details, dict) and details.get('type') == 'channel':
            admin = _telegram('getChatMember', {
                'chat_id': details.get('id'), 'user_id': me.get('id')})
        rights = isinstance(admin, dict) and admin.get('status') in ('creator', 'administrator') and (
            admin.get('status') == 'creator' or admin.get('can_post_messages') is True)
        valid = bool(rights and isinstance(details.get('description'), str)
                     and code in details['description']) if isinstance(details, dict) else False
        payload = {'userId': user_id, 'challenge': code, 'verified': valid}
        if valid:
            payload.update(chatId=str(details.get('id')), title=str(details.get('title', 'کانال'))[:140],
                           username=str(details.get('username', ''))[:40])
        try:
            _server('POST', 'verification-result', payload=payload)
        except (RuntimeError, ValueError):
            LOG.warning('Channel verification response could not be stored')


def send_to_active_channels(report, slot):
    if not TOKEN:
        return 'existing Telegram token missing / skipped'
    _verify_pending_channel_owners(slot)
    try:
        candidates = _server('GET', 'recipients', slot).get('recipients', [])
    except (ValueError, RuntimeError) as exc:
        LOG.warning('Subscriber delivery unavailable: %s', exc)
        return 'server unavailable / skipped'
    if not isinstance(candidates, list):
        LOG.warning('Subscriber response malformed')
        return 'invalid server response / skipped'
    sent = skipped = failed = 0
    for item in candidates[:2000]:
        chat = item.get('chatId') if isinstance(item, dict) else None
        if not isinstance(chat, str) or not chat.startswith('-100') or not chat[4:].isdigit():
            skipped += 1
            continue
        try:
            claimed = _server('POST', 'claim', slot, {'chatId': chat}).get('claimed')
        except (RuntimeError, ValueError):
            failed += 1
            continue
        if not claimed:
            skipped += 1
            continue
        ok = False
        message_id = ''
        reason = 'unknown'
        try:
            response = requests.post(f'https://api.telegram.org/bot{TOKEN}/sendMessage',
                json={'chat_id': chat, 'text': report, 'disable_web_page_preview': True},
                timeout=(5, 18))
            result = response.json()
            if response.status_code == 200 and result.get('ok') is True:
                ok = True
                message_id = str((result.get('result') or {}).get('message_id', ''))
                sent += 1
            else:
                reason = f'telegram_http_{response.status_code}'
                failed += 1
        except (ValueError, requests.RequestException) as exc:
            reason = 'telegram_connection_' + type(exc).__name__
            failed += 1
        try:
            _server('POST', 'result', slot, {'chatId': chat, 'success': ok,
                'messageId': message_id, 'error': reason})
        except (RuntimeError, ValueError):
            LOG.warning('Subscriber result receipt could not be stored (no automatic retry)')
        time.sleep(0.08)
    LOG.info('Subscriber channels: sent=%d skipped=%d failed=%d', sent, skipped, failed)
    return f'sent:{sent} skipped:{skipped} failed:{failed}'
