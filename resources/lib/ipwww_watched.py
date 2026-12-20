# -*- coding: utf-8 -*-
"""Watched-status helpers for local Kodi state and the BBC iPlayer account."""

import json
import re
import time

import requests
import xbmc

from resources.lib import ipwww_common
from resources.lib.ipwww_common import ADDON, OpenURL

USER_API_BASE = 'https://user.ibl.api.bbc.co.uk/ibl/v1'

_play_event_cache = {}
_auth_checked = False
_auth_ok = False
_network_failed = False
_session = None


def watched_source_is_online() -> bool:
    """Return True when the user selected the online BBC watched-status source."""
    value = (ADDON.getSetting('watched_status_source') or '').strip().lower()
    return value in ('1', 'online')


def extract_episode_id(url: str) -> str:
    """Extract the iPlayer episode PID from an episode page URL."""
    if not url:
        return ''
    match = re.search(r'/iplayer/episode/([a-zA-Z0-9]+)', str(url))
    return match.group(1) if match else ''


def _get_session():
    global _session
    if _session is None:
        _session = requests.Session()
    _session.cookies = ipwww_common.cookie_jar
    _session.headers = ipwww_common.headers
    return _session


def _save_cookies(response) -> None:
    try:
        if response.history:
            ipwww_common.cookie_jar.save(ignore_discard=True)
    except Exception:
        pass


def _ensure_online_session(interactive: bool = False) -> bool:
    global _auth_checked, _auth_ok
    if _auth_checked and (not interactive or _auth_ok):
        return _auth_ok

    _auth_checked = True
    _auth_ok = False

    if ADDON.getSetting('bbc_id_enabled') != 'true':
        xbmc.log('[iPlayer WWW.watched] Online watched status requires BBC iD to be enabled.',
                 xbmc.LOGWARNING)
        return False

    try:
        if ipwww_common.StatusBBCiD():
            _auth_ok = True
        elif ADDON.getSetting('bbc_id_autologin') == 'true':
            _auth_ok = bool(ipwww_common.SignInBBCiD())
            if not _auth_ok and interactive:
                _auth_ok = bool(ipwww_common.CheckLogin())
        elif interactive:
            _auth_ok = bool(ipwww_common.CheckLogin())
    except Exception as err:
        xbmc.log(f'[iPlayer WWW.watched] BBC iD sign-in check failed: {err!r}', xbmc.LOGWARNING)
        _auth_ok = False
    return _auth_ok


def get_play_event(episode_id: str, interactive: bool = False):
    """Return the BBC play event for an episode, or None when there is none."""
    global _network_failed
    if not episode_id or _network_failed:
        return None

    now = time.monotonic()
    cached = _play_event_cache.get(episode_id)
    if cached is not None and now - cached[0] < 10:
        return cached[1]

    if not _ensure_online_session(interactive=interactive):
        return None

    url = f'{USER_API_BASE}/user/plays/{episode_id}'
    try:
        resp = _get_session().get(url, timeout=(4, 10))
        _save_cookies(resp)
    except requests.exceptions.RequestException as err:
        _network_failed = True
        xbmc.log(f'[iPlayer WWW.watched] Failed to fetch play event for {episode_id}: {err!r}',
                 xbmc.LOGWARNING)
        return None

    if resp.status_code == 404:
        _play_event_cache[episode_id] = (now, None)
        return None
    if resp.status_code in (401, 403) and interactive and ipwww_common.CheckLogin():
        try:
            resp = _get_session().get(url, timeout=(4, 10))
            _save_cookies(resp)
        except requests.exceptions.RequestException as err:
            _network_failed = True
            xbmc.log(f'[iPlayer WWW.watched] Failed to fetch play event for {episode_id}: {err!r}',
                     xbmc.LOGWARNING)
            return None
        if resp.status_code == 404:
            _play_event_cache[episode_id] = (now, None)
            return None
    if not resp.ok:
        xbmc.log(f'[iPlayer WWW.watched] Play event request for {episode_id} returned HTTP '
                 f'{resp.status_code}.', xbmc.LOGWARNING)
        return None

    try:
        event = resp.json()
    except ValueError:
        xbmc.log(f'[iPlayer WWW.watched] Invalid play event JSON for {episode_id}.', xbmc.LOGWARNING)
        return None
    if not isinstance(event, dict):
        return None
    _play_event_cache[episode_id] = (now, event)
    return event


def is_watched_online(episode_id: str) -> bool:
    """Return True when the BBC account reports the episode as finished/watched."""
    event = get_play_event(episode_id)
    if not event:
        return False
    return str(event.get('action', '')).lower() == 'ended'


def _get_episode_version(episode_id: str):
    """Return (version_id, duration_seconds) for an episode page, or None."""
    if not episode_id:
        return None
    try:
        html = OpenURL(f'https://www.bbc.co.uk/iplayer/episode/{episode_id}')
    except Exception as err:
        xbmc.log(f'[iPlayer WWW.watched] Failed to load episode page for {episode_id}: {err!r}',
                 xbmc.LOGWARNING)
        return None

    match = re.search(r'window\.__IPLAYER_REDUX_STATE__\s*=\s*(.*?);\s*</script>', html, re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(1))
        except ValueError:
            return None
    else:
        match = re.search(r'window\.__INITIAL_DATA__\s*=\s*(.*?);\s*</script>', html, re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(1))
            if isinstance(data, str):
                data = json.loads(data)
        except ValueError:
            return None
    if not isinstance(data, dict):
        return None

    versions = data.get('versions') or []
    if not versions:
        return None

    version = None
    for item in versions:
        if isinstance(item, dict) and item.get('kind') == 'original':
            version = item
            break
    if version is None:
        version = versions[0]
    if not isinstance(version, dict):
        return None

    version_id = version.get('id') or ''
    if not version_id:
        return None

    seconds = None
    duration = version.get('duration')
    if isinstance(duration, dict):
        seconds = duration.get('seconds')
        if seconds is None:
            value = str(duration.get('value') or '')
            m = re.match(r'^PT(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?$', value)
            if m:
                hours, minutes, secs = (float(x or 0) for x in m.groups())
                seconds = hours * 3600 + minutes * 60 + secs
    try:
        seconds = int(round(float(seconds))) if seconds is not None else 0
    except (TypeError, ValueError):
        seconds = 0
    return version_id, seconds


def _post_play_event(payload: dict, interactive: bool = False) -> bool:
    if not _ensure_online_session(interactive=interactive):
        return False

    url = f'{USER_API_BASE}/user/plays'
    try:
        resp = _get_session().post(url, json=payload, timeout=(4, 10))
        _save_cookies(resp)
    except requests.exceptions.RequestException as err:
        xbmc.log(f'[iPlayer WWW.watched] Failed to update play event for '
                 f'{payload.get("id")}: {err!r}', xbmc.LOGWARNING)
        return False

    if resp.status_code in (401, 403) and interactive and ipwww_common.CheckLogin():
        try:
            resp = _get_session().post(url, json=payload, timeout=(4, 10))
            _save_cookies(resp)
        except requests.exceptions.RequestException as err:
            xbmc.log(f'[iPlayer WWW.watched] Failed to update play event for '
                     f'{payload.get("id")}: {err!r}', xbmc.LOGWARNING)
            return False

    if not resp.ok:
        xbmc.log(f'[iPlayer WWW.watched] Updating play event for {payload.get("id")} returned '
                 f'HTTP {resp.status_code}: {resp.text[:200]}', xbmc.LOGWARNING)
        return False

    try:
        _play_event_cache[payload['id']] = (time.monotonic(), dict(payload))
    except KeyError:
        pass
    return True


def mark_watched_online(episode_id: str) -> bool:
    """Mark an episode as watched on the BBC iPlayer account."""
    if not episode_id:
        return False
    info = _get_episode_version(episode_id)
    if not info:
        return False
    version_id, seconds = info
    payload = {
        'action': 'ended',
        'id': episode_id,
        'version_id': version_id,
        'offset': seconds,
    }
    return _post_play_event(payload, interactive=True)


def mark_unwatched_online(episode_id: str) -> bool:
    """Clear the watched state on the BBC iPlayer account."""
    if not episode_id:
        return False
    info = _get_episode_version(episode_id)
    if not info:
        return False
    version_id, _seconds = info
    payload = {
        'action': 'paused',
        'id': episode_id,
        'version_id': version_id,
        'offset': 0,
    }
    return _post_play_event(payload, interactive=True)


def set_local_watched(item_path: str, watched: bool) -> bool:
    """Update Kodi's local watched state for a plugin URL."""
    if not item_path:
        return False
    params = {
        'file': item_path,
        'media': 'video',
        'playcount': 1 if watched else 0,
        'resume': {'position': 0, 'total': 0},
    }
    request = json.dumps({
        'jsonrpc': '2.0',
        'id': 1,
        'method': 'Files.SetFileDetails',
        'params': params,
    })
    try:
        raw = xbmc.executeJSONRPC(request)
        result = json.loads(raw)
    except Exception as err:
        xbmc.log(f'[iPlayer WWW.watched] Local watched update failed: {err!r}', xbmc.LOGWARNING)
        return False
    if isinstance(result, dict) and result.get('error'):
        xbmc.log(f'[iPlayer WWW.watched] Local watched update error: {result["error"]!r}',
                 xbmc.LOGWARNING)
        return False
    return True
