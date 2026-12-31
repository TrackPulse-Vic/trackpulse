import json
import os
import secrets
import shutil

from scripts.lock import locked


API_KEYS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             'databases', 'apiKeys.json')


def checkKey(key):
    try:
        with open(API_KEYS_PATH, 'r', encoding='utf-8') as f:
            api_keys = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None, False

    key_info = api_keys.get(key)
    if key_info:
        user_id = key_info.get("user_id")
        privileged_value = key_info.get("privileged", key_info.get("privlidged", False))
        privileged = privileged_value is True or str(privileged_value).lower() == "true"
        return user_id, privileged
    return None, False


def generateKey(user_id):
    if not user_id:
        raise ValueError('A user ID is required to generate an API key')

    with locked():
        api_keys = _readKeys()
        key = secrets.token_urlsafe(32)
        while key in api_keys:
            key = secrets.token_urlsafe(32)

        api_keys[key] = {
            'user_id': user_id,
            'privileged': False,
        }
        _saveKeys(api_keys)
    return key


def countKeys(user_id):
    return sum(info.get('user_id') == user_id for info in _readKeys().values())


def deleteKeys(user_id):
    '''Every key someone has made stops working. Returns how many there were.'''
    if not user_id:
        raise ValueError('A user ID is required to delete API keys')
    with locked():
        api_keys = _readKeys()
        kept = {key: info for key, info in api_keys.items() if info.get('user_id') != user_id}
        if len(kept) != len(api_keys):
            _saveKeys(kept)
    return len(api_keys) - len(kept)


def _readKeys():
    try:
        with open(API_KEYS_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as exc:
        raise RuntimeError('The API key store contains invalid JSON') from exc


def _saveKeys(api_keys):
    # swapped in all at once, so nobody's key fails while it's being written
    new = f'{API_KEYS_PATH}.new'
    with open(new, 'w', encoding='utf-8') as f:
        json.dump(api_keys, f, indent=4)
        f.write('\n')
    if os.path.exists(API_KEYS_PATH):
        shutil.copymode(API_KEYS_PATH, new)
    os.replace(new, API_KEYS_PATH)
