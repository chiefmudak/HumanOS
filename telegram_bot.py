"""Run the HumanOS Telegram menu with TELEGRAM_BOT_TOKEN set in the environment."""

import json
import os
import sys
import time
from urllib.request import Request, urlopen

PUBLIC_URL = 'https://humanos-7rq2.onrender.com'
KEYBOARD = {'inline_keyboard': [
    [{'text': 'Открыть личный кабинет', 'web_app': {'url': PUBLIC_URL + '/?open=cabinet'}}],
    [{'text': 'Демо', 'web_app': {'url': PUBLIC_URL + '/?open=demo'}}],
]}


def api(token, method, payload):
    request = Request(f'https://api.telegram.org/bot{token}/{method}',
                      data=json.dumps(payload).encode(),
                      headers={'Content-Type': 'application/json'})
    with urlopen(request, timeout=40) as response:
        body = json.load(response)
    if not body['ok']:
        raise RuntimeError('Telegram API rejected the request')
    return body['result']


def main():
    token = os.environ.get('TELEGRAM_BOT_TOKEN')
    if not token:
        raise SystemExit('Set TELEGRAM_BOT_TOKEN before starting the bot.')
    try:
        bot = api(token, 'getMe', {})
    except (OSError, ValueError, RuntimeError) as error:
        print(f'Telegram connection failed ({type(error).__name__}).')
        raise SystemExit(1) from None
    print(f"https://t.me/{bot['username']}", flush=True)
    if '--check' in sys.argv:
        return
    offset = 0
    while True:
        try:
            updates = api(token, 'getUpdates', {'offset': offset, 'timeout': 25, 'allowed_updates': ['message']})
            for update in updates:
                message = update.get('message', {})
                chat = message.get('chat', {})
                command = message.get('text', '').split(maxsplit=1)
                if chat.get('type') == 'private' and command and command[0] in ('/start', '/menu'):
                    api(token, 'sendMessage', {'chat_id': chat['id'], 'text': 'HumanOS',
                                               'reply_markup': KEYBOARD})
                offset = update['update_id'] + 1
        except (OSError, ValueError, RuntimeError) as error:
            print(f'Telegram connection failed ({type(error).__name__}). Retrying.', flush=True)
            time.sleep(5)


if __name__ == '__main__':
    main()
