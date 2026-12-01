"""Optional paid Telegram fan-out using the SAME existing market dispatch.

No new workflow or scheduler. Private channel membership stays on CurrencyTel Node;
only verified active recipients are returned to this short-lived GitHub runner.
"""
from __future__ import annotations
import logging, os, time
import requests

LOG = logging.getLogger(__name__)
API = os.environ.get('CT_CHANNELS_API_BASE', 'https://currencytel.ir').rstrip('/')
KEY = os.environ.get('CT_CHANNELS_DISPATCH_KEY', '')
TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN') or os.environ.get('BOT_TOKEN') or ''


def _server(method, suffix, slot, payload=None):
    url = f'{API}/__ct/channel-bot/{suffix}'
    try:
        response = requests.request(method, url, params={'slot': slot},
            headers={'Authorization': f'Bearer {KEY}', 'Accept': 'application/json'},
            json=payload, timeout=(5, 15), allow_redirects=False)
        if response.status_code != 200:
            raise RuntimeError(f'CurrencyTel service API returned HTTP {response.status_code}')
        data = response.json()
        if not isinstance(data, dict) or data.get('ok') is not True:
            raise RuntimeError('CurrencyTel service returned an unexpected response')
        return data
    except requests.RequestException as exc:
        # Never log Authorization headers or URL token query params.
        raise RuntimeError(f'Service connection failed: {type(exc).__name__}') from None


def send_to_active_channels(report, slot):
    if len(KEY) < 32 or not TOKEN:
        return 'not configured / skipped'
    try:
        candidates = _server('GET', 'recipients', slot).get('recipients', [])
    except (ValueError, RuntimeError) as exc:
        LOG.warning('Subscriber delivery unavailable: %s', exc)
        return 'server unavailable / skipped'
    if not isinstance(candidates, list):
        LOG.warning('Subscriber response malformed')
        return 'invalid server response / skipped'
    sent = skipped = failed = 0
    for number, item in enumerate(candidates[:2000]):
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
        # Once claimed, an uncertain Telegram network failure is NOT automatically
        # retried: avoiding accidental duplicates is more important than a resend.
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
        # Global limit is ~30/s; cap at 15 sends/s allowing other bot traffic.
        time.sleep(0.08)
    LOG.info('Subscriber channels: sent=%d skipped=%d failed=%d', sent, skipped, failed)
    return f'sent:{sent} skipped:{skipped} failed:{failed}'
