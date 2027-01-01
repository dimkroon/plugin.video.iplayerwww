# -*- coding: utf-8 -*-
"""Read online watched status from the BBC iPlayer account."""

import re
import time

import requests
import xbmc

from resources.lib import ipwww_common
from resources.lib.ipwww_common import ADDON

USER_API_BASE = 'https://user.ibl.api.bbc.co.uk/ibl/v1'
IBL_API_BASE = 'https://ibl.api.bbc.co.uk/ibl/v1'

_play_event_cache = {}
_episode_versions_cache = {}
_auth_checked = False
_auth_ok = False
_network_failed = False
_session = None
_LOOKUP_FAILED = object()


def extract_episode_id(url: str) -> str:
    """Extract the iPlayer episode PID from an episode page URL."""
    if not url:
        return ''
    match = re.search(r'/iplayer/episode/([a-zA-Z0-9]+)', str(url))
    return match.group(1) if match else ''


def get_session():
    global _session
    if _session is None:
        _session = requests.Session()
    _session.cookies = ipwww_common.cookie_jar
    _session.headers = ipwww_common.headers
    return _session


def save_cookies(response) -> None:
    try:
        if response.history:
            ipwww_common.cookie_jar.save(ignore_discard=True)
    except Exception:
        pass


def ensure_online_session(interactive: bool = False) -> bool:
    global _auth_checked, _auth_ok
    if _auth_checked and (not interactive or _auth_ok):
        return _auth_ok

    _auth_checked = True
    _auth_ok = False

    if ADDON.getSetting('bbc_id_enabled') != 'true':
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


def get_play_event(episode_id: str):
    """Return the BBC play event for an episode.

    Returns the event dict, None when there is no play event, or _LOOKUP_FAILED
    when the online state could not be determined.
    """
    global _network_failed
    if not episode_id or _network_failed:
        return _LOOKUP_FAILED

    now = time.monotonic()
    cached = _play_event_cache.get(episode_id)
    if cached is not None and now - cached[0] < 10:
        return cached[1]

    if not ensure_online_session():
        return _LOOKUP_FAILED

    url = f'{USER_API_BASE}/user/plays/{episode_id}'
    try:
        resp = get_session().get(url, timeout=(4, 10))
        save_cookies(resp)
    except requests.exceptions.RequestException as err:
        _network_failed = True
        xbmc.log(f'[iPlayer WWW.watched] Failed to fetch play event for {episode_id}: {err!r}',
                 xbmc.LOGWARNING)
        return _LOOKUP_FAILED

    if resp.status_code == 404:
        _play_event_cache[episode_id] = (now, None)
        return None
    if not resp.ok:
        xbmc.log(f'[iPlayer WWW.watched] Play event request for {episode_id} returned HTTP '
                 f'{resp.status_code}.', xbmc.LOGWARNING)
        return _LOOKUP_FAILED

    try:
        event = resp.json()
    except ValueError:
        xbmc.log(f'[iPlayer WWW.watched] Invalid play event JSON for {episode_id}.', xbmc.LOGWARNING)
        return _LOOKUP_FAILED
    if not isinstance(event, dict):
        return _LOOKUP_FAILED
    _play_event_cache[episode_id] = (now, event)
    return event


def parse_duration_seconds(duration) -> float:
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


def get_episode_versions(episode_id: str):
    """Return the versions list for an episode, or None when metadata lookup fails."""
    if not episode_id:
        return None
    now = time.monotonic()
    cached = _episode_versions_cache.get(episode_id)
    if cached is not None and now - cached[0] < 300:
        return cached[1]

    url = f'{IBL_API_BASE}/episodes/{episode_id}'
    try:
        resp = get_session().get(url, timeout=(4, 10))
        save_cookies(resp)
    except requests.exceptions.RequestException as err:
        xbmc.log(f'[iPlayer WWW.watched] Failed to fetch episode metadata for {episode_id}: {err!r}',
                 xbmc.LOGWARNING)
        return None
    if not resp.ok:
        xbmc.log(f'[iPlayer WWW.watched] Episode metadata request for {episode_id} returned HTTP '
                 f'{resp.status_code}.', xbmc.LOGWARNING)
        return None
    try:
        data = resp.json()
    except ValueError:
        xbmc.log(f'[iPlayer WWW.watched] Invalid episode metadata JSON for {episode_id}.', xbmc.LOGWARNING)
        return None
    episodes = data.get('episodes') if isinstance(data, dict) else None
    if not isinstance(episodes, list) or not episodes or not isinstance(episodes[0], dict):
        return None
    versions = episodes[0].get('versions') or []
    versions = [v for v in versions if isinstance(v, dict)]
    if not versions:
        return None
    _episode_versions_cache[episode_id] = (now, versions)
    return versions


def get_episode_timing(episode_id: str, version_id=None):
    """Return (duration_seconds, credits_start) for a played episode version."""
    versions = get_episode_versions(episode_id)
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
    duration = parse_duration_seconds(version.get('duration'))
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


def is_watched_online(episode_id: str):
    """Return True/False when the BBC account state is known, or None if unavailable."""
    event = get_play_event(episode_id)
    if event is _LOOKUP_FAILED:
        return None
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
        return None
    if offset <= 0:
        return False
    timing = get_episode_timing(episode_id, event.get('version_id'))
    if not timing:
        return None
    duration, credits_start = timing
    if credits_start and credits_start > 0 and offset >= credits_start:
        return True
    if duration and duration > 0:
        end_threshold = max(duration - 10.0, duration * 0.95)
        if offset >= end_threshold:
            return True
    return False
