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
IBL_API_BASE = 'https://ibl.api.bbc.co.uk/ibl/v1'

_play_event_cache = {}
_episode_versions_cache = {}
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


def _parse_duration_seconds(duration) -> float:
    """Parse an IBL duration dict into seconds, returning 0 when unknown."""
    if not isinstance(duration, dict):
        return 0
    seconds = duration.get('seconds')
    if seconds is not None:
        try:
            return float(seconds)
        except (TypeError, ValueError):
            pass
    value = str(duration.get('value') or '')
    match = re.match(
        r'^PT(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?$', value)
    if match:
        hours, minutes, secs = (float(part or 0) for part in match.groups())
        return hours * 3600 + minutes * 60 + secs
    return 0


def _get_episode_versions(episode_id: str):
    """Return the versions list for an episode from the lightweight IBL API."""
    if not episode_id:
        return []
    now = time.monotonic()
    cached = _episode_versions_cache.get(episode_id)
    if cached is not None and now - cached[0] < 300:
        return cached[1]

    url = f'{IBL_API_BASE}/episodes/{episode_id}'
    try:
        resp = _get_session().get(url, timeout=(4, 10))
        _save_cookies(resp)
    except requests.exceptions.RequestException as err:
        xbmc.log(f'[iPlayer WWW.watched] Failed to fetch episode metadata for {episode_id}: {err!r}',
                 xbmc.LOGWARNING)
        return []
    if not resp.ok:
        xbmc.log(f'[iPlayer WWW.watched] Episode metadata request for {episode_id} returned HTTP '
                 f'{resp.status_code}.', xbmc.LOGWARNING)
        return []
    try:
        data = resp.json()
    except ValueError:
        xbmc.log(f'[iPlayer WWW.watched] Invalid episode metadata JSON for {episode_id}.', xbmc.LOGWARNING)
        return []
    episodes = data.get('episodes') if isinstance(data, dict) else None
    if not isinstance(episodes, list) or not episodes or not isinstance(episodes[0], dict):
        return []
    versions = episodes[0].get('versions') or []
    versions = [v for v in versions if isinstance(v, dict)]
    _episode_versions_cache[episode_id] = (now, versions)
    return versions


def _get_episode_timing(episode_id: str, version_id=None):
    """Return (duration_seconds, credits_start) for a played episode version."""
    versions = _get_episode_versions(episode_id)
    if not versions:
        return None
    version = None
    if version_id:
        for item in versions:
            if item.get('id') == version_id:
                version = item
                break
    if version is None:
        for item in versions:
            if item.get('kind') == 'original':
                version = item
                break
    if version is None:
        version = versions[0]
    duration = _parse_duration_seconds(version.get('duration'))
    credits_start = version.get('credits_start')
    if credits_start is None:
        for item in versions:
            if isinstance(item.get('credits_start'), (int, float)):
                credits_start = item.get('credits_start')
                break
    try:
        credits_start = float(credits_start) if credits_start is not None else None
    except (TypeError, ValueError):
        credits_start = None
    return duration, credits_start


def is_watched_online(episode_id: str) -> bool:
    """Return True when the BBC account reports the episode as finished/watched."""
    event = get_play_event(episode_id)
    if not event:
        return False
    action = str(event.get('action', '')).lower()
    if action == 'ended':
        return True
    if action != 'paused':
        return False
    try:
        offset = float(event.get('offset') or 0)
    except (TypeError, ValueError):
        return False
    if offset <= 0:
        return False
    timing = _get_episode_timing(episode_id, event.get('version_id'))
    if not timing:
        return False
    duration, credits_start = timing
    if credits_start and credits_start > 0 and offset >= credits_start:
        return True
    if duration and duration > 0:
        end_threshold = max(duration - 10.0, duration * 0.95)
        if offset >= end_threshold:
            return True
    return False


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
