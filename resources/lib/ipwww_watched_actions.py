# -*- coding: utf-8 -*-
"""Context-menu watched actions for iPlayer episodes."""

import json
from urllib.parse import urlencode

import requests
import xbmc

from resources.lib import ipwww_common
from resources.lib import ipwww_watched

USER_API_BASE = ipwww_watched.USER_API_BASE
ACTION_LABEL_COLOR = 'ffa05cff'


def extract_episode_id(url: str) -> str:
    return ipwww_watched.extract_episode_id(url)


def get_local_watched(item_path: str):
    """Return Kodi's local watched state for a plugin URL, or None when unavailable."""
    if not item_path:
        return None
    request = json.dumps({
        'jsonrpc': '2.0',
        'id': 1,
        'method': 'Files.GetFileDetails',
        'params': {'file': item_path, 'media': 'video'},
    })
    try:
        raw = xbmc.executeJSONRPC(request)
        result = json.loads(raw)
    except Exception as err:
        xbmc.log(f'[iPlayer WWW.watched] Local watched lookup failed: {err!r}', xbmc.LOGWARNING)
        return None
    if isinstance(result, dict) and result.get('error'):
        return None
    details = result.get('result', {}).get('filedetails') if isinstance(result, dict) else None
    if not isinstance(details, dict):
        return None
    try:
        return int(details.get('playcount') or 0) > 0
    except (TypeError, ValueError):
        return None


def current_watched_state(episode_id: str, item_path: str):
    """Return (watched, source) using online state when signed in, else local."""
    online = ipwww_watched.is_watched_online(episode_id)
    if online is not None:
        return online, 'online'
    local = get_local_watched(item_path)
    return (bool(local), 'local') if local is not None else (False, 'local')


def context_menu_action(episode_id: str, item_path: str):
    """Return a single Mark Watched / Mark Unwatched context menu entry."""
    if not episode_id:
        return None
    watched, _source = current_watched_state(episode_id, item_path)
    if watched:
        label = ipwww_common.ADDON.getLocalizedString(30609)
        mode = 306
    else:
        label = ipwww_common.ADDON.getLocalizedString(30608)
        mode = 305
    label = f'[COLOR {ACTION_LABEL_COLOR}]{label}[/COLOR]'
    action = 'plugin://plugin.video.iplayerwww?' + urlencode({
        'mode': mode,
        'episode_id': episode_id,
        'item_path': item_path,
    })
    return label, f'RunPlugin({action})'


def _get_episode_version(episode_id: str):
    """Return (version_id, duration_seconds) for an episode, or None."""
    if not episode_id:
        return None
    versions = ipwww_watched.get_episode_versions(episode_id)
    if not versions:
        return None
    version = next((item for item in versions if item.get('kind') == 'original'), versions[0])
    if not isinstance(version, dict):
        return None
    version_id = version.get('id') or ''
    if not version_id:
        return None
    duration = ipwww_watched.parse_duration_seconds(version.get('duration'))
    return version_id, int(round(duration)) if duration else 0


def _post_play_event(payload: dict) -> bool:
    if not ipwww_watched.ensure_online_session(interactive=True):
        return False

    url = f'{USER_API_BASE}/user/plays'
    try:
        resp = ipwww_watched.get_session().post(url, json=payload, timeout=(4, 10))
        ipwww_watched.save_cookies(resp)
    except requests.exceptions.RequestException as err:
        xbmc.log(f'[iPlayer WWW.watched] Failed to update play event for '
                 f'{payload.get("id")}: {err!r}', xbmc.LOGWARNING)
        return False

    if resp.status_code in (401, 403) and ipwww_common.CheckLogin():
        try:
            resp = ipwww_watched.get_session().post(url, json=payload, timeout=(4, 10))
            ipwww_watched.save_cookies(resp)
        except requests.exceptions.RequestException as err:
            xbmc.log(f'[iPlayer WWW.watched] Failed to update play event for '
                     f'{payload.get("id")}: {err!r}', xbmc.LOGWARNING)
            return False

    if not resp.ok:
        xbmc.log(f'[iPlayer WWW.watched] Updating play event for {payload.get("id")} returned '
                 f'HTTP {resp.status_code}: {resp.text[:200]}', xbmc.LOGWARNING)
        return False
    return True


def mark_watched_online(episode_id: str) -> bool:
    info = _get_episode_version(episode_id)
    if not info:
        return False
    version_id, seconds = info
    return _post_play_event({
        'action': 'ended',
        'id': episode_id,
        'version_id': version_id,
        'offset': seconds,
    })


def mark_unwatched_online(episode_id: str) -> bool:
    info = _get_episode_version(episode_id)
    if not info:
        return False
    version_id, _seconds = info
    return _post_play_event({
        'action': 'paused',
        'id': episode_id,
        'version_id': version_id,
        'offset': 0,
    })


def set_local_watched(item_path: str, watched: bool) -> bool:
    """Update Kodi's local watched state for a plugin URL."""
    if not item_path:
        return False
    request = json.dumps({
        'jsonrpc': '2.0',
        'id': 1,
        'method': 'Files.SetFileDetails',
        'params': {
            'file': item_path,
            'media': 'video',
            'playcount': 1 if watched else 0,
            'resume': {'position': 0, 'total': 0},
        },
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


def set_watched(episode_id: str, item_path: str, watched: bool) -> bool:
    """Update the displayed watched state.

    When signed in, updates the BBC account and the local alias used by the
    local watched display; when signed out, only local state is changed.
    """
    if ipwww_watched.ensure_online_session(interactive=True):
        online_ok = mark_watched_online(episode_id) if watched else mark_unwatched_online(episode_id)
        # Also mirror the local state on the clean URL so signing out shows the same state.
        set_local_watched(item_path, watched)
        return online_ok
    return set_local_watched(item_path, watched)
