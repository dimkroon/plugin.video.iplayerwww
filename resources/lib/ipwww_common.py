# -*- coding: utf-8 -*-

from __future__ import annotations
import sys
import os
import re
from datetime import datetime
from urllib.parse import urlencode, urljoin

import requests
from requests.packages import urllib3
#Below is required to get around an ssl issue
urllib3.disable_warnings()
import urllib
import html
import codecs
import time

import xbmc
import xbmcvfs
import xbmcaddon
import xbmcgui
import xbmcplugin

try:
    import cookielib
except:
    import http.cookiejar
    cookielib = http.cookiejar


ADDON = xbmcaddon.Addon(id='plugin.video.iplayerwww')
# Pre-translate text because it's used very often.
TXT_ADD_TO_WATCHLIST = ADDON.getLocalizedString(30606)
TXT_MARK_WATCHED = ADDON.getLocalizedString(30608)
TXT_MARK_UNWATCHED = ADDON.getLocalizedString(30609)


class IpwwwError(Exception):
    pass


class GeoBlockedError(IpwwwError):
    def __init__(self, url):
        super().__init__()
        self.url = url
    def __str__(self):
        return translation(30401)
    def __repr__(self):
        return ''.join(("GeoBlockedError for url '",  self.url, '."'))


class WebRequestError(IpwwwError):
    def __init__(self, err_msg, response):
        self.status_code = response.status_code
        self.content = response.content
        super().__init__(err_msg)


def tp(path):
    return xbmcvfs.translatePath(path)


def unescape(string):
    return html.unescape(string)



def GetAddonInfo():
    addon_info = {"id": addonid,
                  "addon": ADDON,
                  "language": ADDON.getLocalizedString,
                  "version": ADDON.getAddonInfo("version"),
                  "path": ADDON.getAddonInfo("path"),
                  "profile": tp(ADDON.getAddonInfo('profile'))}
    return addon_info


addonid = "plugin.video.iplayerwww"
addoninfo = GetAddonInfo()
DIR_USERDATA = tp(addoninfo["profile"])
icondir = 'resource://resource.images.iplayerwww/media/'
cookie_jar = None
user_agent = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:130.0) Gecko/20100101 Firefox/130.0'
headers = {'User-Agent': user_agent}


if(not os.path.exists(DIR_USERDATA)):
    os.makedirs(DIR_USERDATA)


def translation(id):
    return ADDON.getLocalizedString(id)


def ParseImageUrl(url):
    return url.replace("{recipe}", "832x468")


def download_subtitles(url):
    # Download and Convert the TTAF format to srt
    # SRT:
    # 1
    # 00:01:22,490 --> 00:01:26,494
    # Next round!
    #
    # 2
    # 00:01:33,710 --> 00:01:37,714
    # Now that we've moved to paradise, there's nothing to eat.
    #

    # TT:
    # <p begin="0:01:12.400" end="0:01:13.880">Thinking.</p>
    outfile = os.path.join(DIR_USERDATA, 'iplayer.srt')
    # print("Downloading subtitles from %s to %s",url, outfile)
    with open(outfile, 'w', encoding='utf-8') as fw:
        if not url:
            fw.write("1\n0:00:00,001 --> 0:01:00,001\nNo subtitles available\n\n")
            return

        txt = OpenURL(url)
        # print(txt)

        # get styles
        styles = []
        match = re.search(r'<styling>(.+?)</styling>', txt, re.DOTALL)
        if match:
            match = re.findall(r'<style(.*?)>', match.group(1), re.DOTALL)
            if match:
                for style_line in match:
                    match = re.search(r'id="(.*?)"', style_line, re.DOTALL)
                    id = None
                    if match:
                        id = match.group(1)

                    match = re.search(r'color="(.*?)"', style_line, re.DOTALL)
                    if match:
                        # Some of the subtitle files use #ffffff color coding, others use plain text.
                        if match.group(1).startswith('#'):
                            styles.append((id, match.group(1)[0:7]))
                        else:
                            if (match.group(1)=='white'):
                                styles.append((id, '#ffffff'))
                            elif (match.group(1)=='yellow'):
                                styles.append((id, '#ffff00'))
                            elif (match.group(1)=='cyan'):
                                styles.append((id, '#00ffff'))
                            elif (match.group(1)=='lime'):
                                styles.append((id, '#00ff00'))
                            else:
                                styles.append((id, match.group(1)))
        else:
            # In case no styles are found, we at least need to define the default (white).
            styles = [('0', '#ffffff')]
        # print("Retrieved styles")
        # print(styles)

        # get body
        body = re.search(r'<body.*?>(.+?)</body>', txt, re.DOTALL)
        if body:
            # print("Located body")
            # print(body.group(1).encode('utf-8'))
            frames = re.findall(r'<p(.*?)>(.*?)</p>', body.group(1), re.DOTALL)
            # frames = re.findall(r'<p.*?begin=\"(.*?)".*?end=\"(.*?)".*?style="(.*?)".*?>(.*?)</p>', body.group(1), re.DOTALL)
            if frames:
                index = 1
                # print("Found %s frames"%len(frames))
                # print(frames)
                p = re.compile(r'<span(.*?)>(.*?)</span>')
                old_split = 999
                old_mil = 999
                for formatting, content in frames:
                    start = ''
                    match = re.search(r'begin=\"(.*?)"', formatting, re.DOTALL)
                    if match:
                        start = match.group(1)
                    end = ''
                    match = re.search(r'end=\"(.*?)"', formatting, re.DOTALL)
                    if match:
                        end = match.group(1)

                    match = re.search(r'style=\"(.*?)"', formatting, re.DOTALL)
                    if match:
                        style = match.group(1)
                    else:
                        # If no style is found, we assume that first style should be applied.
                        style = styles[0][0]
                    # print("Style is "+style)
                    start_split = re.split(r'\.',start)
                    # print start_split
                    if(len(start_split)>1):
                        start_mil_f = start_split[1].ljust(3, '0')
                    else:
                        start_mil_f = "000"
                    end_split = re.split(r'\.',end)
                    if(len(end_split)>1):
                        end_mil_f = end_split[1].ljust(3, '0')
                    else:
                        end_mil_f = "000"

                    text = ''
                    default_color = [value for (style_id, value) in styles if style == style_id]
                    spans = re.search(r'<span', content, re.DOTALL)
                    if spans:
                        cflag = False
                        default_color = [value for (style_id, value) in styles if style == style_id]
                        if default_color:
                            color = default_color[0]
                        else:
                            # Sometimes the style does not have any color information, use the color information of the first style instead.
                            default_color = [styles[0][1]]
                            color = default_color[0]
                        content_split=p.split(content)
                        for part in content_split:
                            if part:
                                match = re.search(r'color="(.*?)"', part, re.DOTALL)
                                match2 = re.search(r'style="(.*?)"', part, re.DOTALL)
                                if match:
                                    # New style ttml: style is set per display (or not at all), and within each
                                    # display, there may be several substyles defined by <span tts:color=
                                    if (match.group(1)=='white'):
                                        color = '#ffffff'
                                    elif (match.group(1)=='yellow'):
                                        color = '#ffff00'
                                    elif (match.group(1)=='cyan'):
                                        color = '#00ffff'
                                    elif (match.group(1)=='lime'):
                                        color = '#00ff00'
                                    else:
                                        color = match.group(1)
                                    cflag = True
                                    continue
                                elif match2:
                                    # Old style ttml: Everything is encapsulated in <span style= statements
                                    color = [value for (style_id, value) in styles if match2.group(1) == style_id][0]
                                    cflag = True
                                    continue
                                elif cflag == False:
                                    color = default_color[0]
                                text=text+'<font color="'+color+'">'+part+'</font>'
                                cflag = False
                    else:
                        text=text+'<font color="'+default_color[0]+'">'+content+'</font>'

                    # Get correct line breaks according to SRT
                    text = re.sub(r'<br\s?/>', '\n', text)
                    if (old_split == start_split[0] and old_mil == start_mil_f):
                        entry = "%s\n" % (text)
                    else:
                        entry = "\n%d\n%s,%s --> %s,%s\n%s\n" % (index, start_split[0], start_mil_f, end_split[0], end_mil_f, text)
                    old_split = start_split[0]
                    old_mil = start_mil_f
                    if entry:
                        # Remove empty line breaks
                        final = re.sub(r'\n\s*\n', '\n', entry)
                        fw.write(final)
                        index += 1
    return outfile


def InitialiseCookieJar():
    cookie_file = os.path.join(DIR_USERDATA,'iplayer.cookies')
    cj = cookielib.LWPCookieJar(cookie_file)
    if(os.path.exists(cookie_file)):
        try:
            cj.load(ignore_discard=True)
        except:
            xbmcgui.Dialog().notification(translation(30400), translation(30402), xbmcgui.NOTIFICATION_ERROR)
    return cj

cookie_jar = InitialiseCookieJar()


def SignInBBCiD(cookies=cookie_jar):
    with requests.Session() as session:
        session.headers = headers
        session.cookies = cookies
        # Obtain token cookies for domain .bbc.co.uk.
        resp = session.get('https://session.bbc.co.uk/session')
        if resp.url.startswith('https://www.bbc.co.uk/'):
            # Being redirected to the main page: already signed-in, or expired tokens have been refreshed
            return True
        match = re.search(r'href="/signin/forgotten/credentials\?([^"]+)"', resp.text)
        if match:
            # The link obtained by the regex refers to a url used to post a request to reset a password,
            # but it uses the same querystring as a login request.
            query_string = unescape(match[1])
            login_url = 'https://account.bbc.com/auth/password?' + query_string
            resp = session.post(login_url,
                                data={'username': ADDON.getSetting('bbc_id_username'),
                                      'password': ADDON.getSetting('bbc_id_password')})
        else:
            # Current BBC account sign-in page (React app). Use its no-JavaScript form fallback.
            noscript = re.search(r'<noscript><meta http-equiv="refresh" content="0;url=([^"]+)"',
                                 resp.text, re.IGNORECASE | re.DOTALL)
            if not noscript:
                return False
            signin_url = urljoin(resp.url, unescape(noscript.group(1)))
            form_page = session.get(signin_url)
            form = re.search(r'<form([^>]*)>(.*?)</form>', form_page.text,
                             re.IGNORECASE | re.DOTALL)
            if not form:
                return False
            action_match = re.search(r'action="([^"]*)"', form.group(1), re.IGNORECASE)
            action = urljoin(form_page.url, unescape(action_match.group(1))) if action_match else form_page.url
            data = {}
            for input_match in re.finditer(r'<input([^>]*)>', form.group(2), re.IGNORECASE):
                attrs = input_match.group(1)
                name_match = re.search(r'name="([^"]*)"', attrs, re.IGNORECASE)
                if not name_match:
                    continue
                value_match = re.search(r'value="([^"]*)"', attrs, re.IGNORECASE)
                data[unescape(name_match.group(1))] = unescape(value_match.group(1)) if value_match else ''
            data['username'] = ADDON.getSetting('bbc_id_username')
            data['password'] = ADDON.getSetting('bbc_id_password')
            resp = session.post(action, data=data)
        # If sign in is successful the response should redirect several times and end up on
        # www.bbc.co.uk. The authentication cookies are set in the intermediate responses.
        # Authentication failures are redirected to account.bbc.com/auth.
        if not resp.url.startswith('https://www.bbc.co'):
            return False

        # Obtain, or refresh token cookies for domain .bbc.com
        # With cookies for account.bbc.com now present, there is no need to provide credentials again.
        # Just follow all redirects to pick up the authentication cookies and check if the final
        # page is www.bbc.com or www.bbc.co.uk.
        resp = session.head('https://session.bbc.com/session', allow_redirects=True)
        if not resp.url.startswith('https://www.bbc.co'):
            return False

    cookies.save(ignore_discard=True)
    # xbmcgui.Dialog().notification(translation(30308), translation(30309))
    return True


def SignOutBBCiD():
    """Sign out from BBC account

    Clearing the cookie jar is absolutely enough to get signed out, but
    let's be nice and inform the Beeb as well.
    """
    sign_out_url="https://account.bbc.com/signout"
    try:
        OpenURL(sign_out_url)
    except:
        pass
    cookie_jar.clear()
    cookie_jar.save()
    xbmcgui.Dialog().notification(translation(30326), translation(30309))


def StatusBBCiD(cookies=cookie_jar):
    """Check authentication status.
    Return True if already authenticated or token refresh succeeded.
    Return False when the user needs to sign-in.

    Authentication check is done by a request to account.bbc.com/account.
    - If the server returns the account page the current access tokens are valid.
    - If not, the server redirects to session.bbc.com/session.
    At a request to session.bbc.com/session the server either:
    - redirects to account.bbc.com/auth, i.e. the user needs to sign in.
    - or sets new token cookies for domain bbc.com and redirects to
      session.bbc.co.uk/session,
    which sets new token cookies for domain bbc.co.uk and redirects back to
    account.bbc.com/account; the page that was originally requested.

    """
    account_page = 'https://account.bbc.com/account'

    with requests.Session() as session:
        session.cookies = cookies
        # Make a request to the account page and follow all redirects
        response = session.head(account_page, headers=headers, allow_redirects=True)

    if response.url == account_page:
        if response.history:
            # Access token has been refreshed when redirected.
            cookies.save()
        return True
    else:
        return False


def CheckLogin():
    if ADDON.getSetting('bbc_id_enabled') != 'true':
        xbmcgui.Dialog().ok(translation(30308), translation(30311))
    else:
        if ADDON.getSetting('bbc_id_autologin') == 'true':
            attemptLogin = True
        else:
            attemptLogin = xbmcgui.Dialog().yesno(translation(30308), translation(30312))
        if attemptLogin:
            if SignInBBCiD():
                if ADDON.getSetting('bbc_id_autologin') == 'false':
                    xbmcgui.Dialog().notification(translation(30308), translation(30309))
                return True
            else:
                xbmcgui.Dialog().notification(translation(30308), translation(30310))
    return False


def OpenRequest(method, url, *args, **kwargs):
    with requests.Session() as session:
        session.cookies = cookie_jar
        session.headers = headers
        exit_on_error = kwargs.pop('exit_on_error', False)
        kwargs.setdefault('timeout', (4, 10))
        try:
            resp = session.request(method, url, *args, **kwargs)
            resp.raise_for_status()
        except requests.exceptions.RequestException as e:
            xbmc.log(f"'{method}' request to '{url}' failed: {e!r}")
            if isinstance(e, requests.HTTPError):
                if e.response.status_code == 403:
                    e = GeoBlockedError(url)
                else:
                    e = WebRequestError(str(e), e.response)
            raise e
        try:
            # Refreshed token cookies are set on intermediate requests.
            # Only save if there have been any.
            if resp.history:
                # Set ignore_discard to overcome issue of not having session
                # as cookie_jar is reinitialised for each action.
                cookie_jar.save(ignore_discard=True)
        except:
            pass
        return resp.content.decode('utf-8')


def OpenURL(url):
    r = OpenRequest('get', url)
    return unescape(r)


def OpenURLPost(url, post_data):

    headers_ssl = {
                   'User-Agent': user_agent,
                   'Host':'ssl.bbc.co.uk',
                   'Accept':'*/*',
                   'Referer':'https://ssl.bbc.co.uk/id/signin',
                   'Content-Type':'application/x-www-form-urlencoded'}
    try:
        r = requests.post(url, headers=headers_ssl, data=post_data, allow_redirects=False,
                          cookies=cookie_jar)
    except requests.exceptions.RequestException as e:
        dialog = xbmcgui.Dialog()
        dialog.ok(translation(30400), "%s" % e)
        sys.exit(1)
    try:
        for cookie in r.cookies:
            cookie_jar.set_cookie(cookie)
        #Set ignore_discard to overcome issue of not having session
        #as cookie_jar is reinitialised for each action.
        cookie_jar.save(ignore_discard=True)
    except:
        pass
    return r


def DeleteUrl(url, **kwargs):
    with requests.Session() as session:
        session.cookies = cookie_jar
        session.headers = headers
        r = session.delete(url, **kwargs)
        r.raise_for_status()
        try:
            if r.history:
                cookie_jar.save(ignore_discard=True)
        except:
            pass


def PostJson(url, data):
    return OpenRequest('post', url, json=data)


def GetCookieJar():
    return cookie_jar


# Creates a 'urlencoded' string from a unicode input
def utf8_quote_plus(unicode):
    return urllib.parse.quote_plus(unicode.encode('utf-8'))


# Gets a unicode string from a 'urlencoded' string
def utf8_unquote_plus(str):
    return urllib.parse.unquote_plus(str)



def duration_2_secs(duration: str) -> int | None:

    """Convert a string containing duration in various formats to the corresponding number of seconds.

    supported formats:

    * '62' - a single number of minutes
    * '1,32 hrs' - hours as float
    * '78 min[s]' - number of minutes as integer, with optional 's'.
    * '1h 35m' - hours and minutes, where both hours and minutes are optional.
    * 'PT1H32M' - ISO 8601 duration.

    """

    if not duration:
        return None

    if duration.startswith("P"):
        return iso_duration_2_seconds(duration)

    hours = 0
    minutes = 0

    try:
        splits = duration.split()
        if len(splits) == 2:
            # format '62 min[s]'
            if splits[1] in ('min', 'mins'):
                return int(splits[0]) * 60
            if splits[1] == 'hrs':
                # format '1.56 hrs'
                return int(float(splits[0]) * 3600)

        for t_str in splits:
            if t_str.endswith('h'):
                # format '2h 15m' or '2h'
                hours = int(t_str[:-1])
            elif t_str.endswith('m'):
                minutes = int(t_str[:-1])
            elif len(splits) == 1:
                # format '62'
                minutes = int(t_str)

        return int(hours) * 3600 + int(minutes) * 60

    except (ValueError, AttributeError, IndexError):
        return None


def iso_duration_2_seconds(iso_str: str) -> int | None:
    """Convert an ISO 8601 duration string into seconds.

    Simple parser to match durations found in films and tv episodes.
    Handles only hours, minutes and seconds.

    """
    try:
        if len(iso_str) > 3:
            import re
            match = re.match(r'^PT(?:([\d.]+)H)?(?:([\d.]+)M)?(?:([\d.]+)S)?$', iso_str)
            if match:
                hours, minutes, seconds = match.groups(default=0)
                return int(float(hours) * 3600 + float(minutes) * 60 + float(seconds))
    except (ValueError, AttributeError, TypeError):
        pass
    return None


def seconds_2_iso_duration(secs: int | float):
    hrs, secs = divmod(secs, 3600)
    mins, secs = divmod(secs, 60)
    iso_duration = f'PT{int(hrs)}H{int(mins)}M{secs:.4g}S'
    return iso_duration


def strptime(dt_str: str, format: str):
    """A bug free alternative to `datetime.datetime.strptime(...)`"""
    return datetime(*(time.strptime(dt_str, format)[0:6]))


def AddMenuEntry(name, mode, iconimage=None, description='', aired=None, resume_time='', total_time='',
                 programme_id=None, episode_id=None, context_mnu=None, item_position=None, callb_kwargs=None,
                 episode_pid=None, online_state=None):
    """Adds a new line to the Kodi list of playables.
    It is used in multiple ways in the plugin, which are distinguished by modes.
    """

    if not iconimage:
        iconimage="DefaultFolder.png"

    if callb_kwargs is None:
        callb_kwargs = {'mode': mode}
    else:
        callb_kwargs = dict(callb_kwargs)
        callb_kwargs['mode'] = mode

    local_path = ''.join((sys.argv[0], '?', urlencode(callb_kwargs)))
    if online_state is not None:
        callb_kwargs['_ws'] = 'online'
        callb_kwargs['_w'] = '1' if online_state else '0'
    querstring = urlencode(callb_kwargs)
    listitem_url = ''.join((sys.argv[0], '?', querstring))

    if aired:
        ymd = aired.split('-')
        date_string = ymd[2] + '/' + ymd[1] + '/' + ymd[0]
    else:
        date_string = ""

    # Modes 201-299 will create a new playable line, otherwise create a new directory line.
    if mode in (201, 202, 203, 205, 211, 212, 213, 214):
        isFolder = False
    # Modes 119 (sign out) and 190 (new search) are not folders, but are also not playable.
    elif mode in (119, 190):
        isFolder = False
    else:
        isFolder = True

    listitem = xbmcgui.ListItem(label=name, label2=description, offscreen=True)
    listitem.setArt({'icon':'DefaultFolder.png', 'thumb':iconimage})

    info = {
        "title": name,
        "plot": description,
        "plotoutline": description}

    if online_state is not None:
        info["playcount"] = 1 if online_state else 0

    if aired:
        info.update({
            "date": date_string,
            "aired": aired})

    if mode in (201, 202, 203, 205, 211, 212, 213):
        # Playable items
        info["mediatype"] = "episode"

        if total_time:
            info['duration'] = int(total_time)

        if resume_time:
            listitem.setProperty('ResumeTime', resume_time)
            listitem.setProperty('TotalTime', total_time if total_time else '7200')

    listitem.setInfo("video", info)

    if context_mnu is None:
        context_mnu = []
    else:
        context_mnu = list(context_mnu)
    if programme_id:
        context_mnu.append((TXT_ADD_TO_WATCHLIST,
                            f'RunPlugin(plugin://plugin.video.iplayerwww?mode=303&programme_id={programme_id})'))
    elif episode_id:
        context_mnu.append((TXT_ADD_TO_WATCHLIST,
                            f'RunPlugin(plugin://plugin.video.iplayerwww?mode=303&episode_id={episode_id})'))
    if episode_pid:
        mark_base = {'episode_id': episode_pid, 'item_path': local_path}
        mark_watched_url = 'plugin://plugin.video.iplayerwww?' + urlencode(dict(mark_base, mode=305))
        mark_unwatched_url = 'plugin://plugin.video.iplayerwww?' + urlencode(dict(mark_base, mode=306))
        context_mnu.append((TXT_MARK_WATCHED, f'RunPlugin({mark_watched_url})'))
        context_mnu.append((TXT_MARK_UNWATCHED, f'RunPlugin({mark_unwatched_url})'))

    if context_mnu:
        listitem.addContextMenuItems(context_mnu)

    video_streaminfo = {'codec': 'h264'}
    if not isFolder:
        listitem.setProperty('inputstream', 'inputstream.adaptive')
        listitem.setProperty('inputstream.adaptive.manifest_type', 'mpd')

    # Modes 119 (sign out) and 190 (new search) are not folders, but also not playable.
    if mode in (119, 190):
        listitem.setProperty("IsPlayable", 'false')
    else:
        listitem.setProperty("IsPlayable", str(not isFolder).lower())
    listitem.setProperty("IsFolder", str(isFolder).lower())
    listitem.setProperty("Property(Addon.Name)", "iPlayer WWW")
    if item_position in ('top', 'bottom'):
        listitem.setProperty('SpecialSort', item_position)
    xbmcplugin.addDirectoryItem(handle=int(sys.argv[1]),
                                url=listitem_url, listitem=listitem, isFolder=isFolder)
    xbmcplugin.setContent(int(sys.argv[1]), 'episodes')
    return True


def KidsMode():
    dialog = xbmcgui.Dialog()
    old_password = ''
    try:
        old_password = ADDON.getSetting('kids_password')
        old_password = old_password.decode('base64', 'strict')
    except:
        pass
    password = ''
    if old_password:
        password = dialog.input(translation(30181), type=xbmcgui.INPUT_ALPHANUM)
    if old_password == password:
        new_password = dialog.input(translation(30182), type=xbmcgui.INPUT_ALPHANUM)
        ADDON.setSetting('kids_password',new_password.encode('base64','strict'))
    quit()

def ShowLicenceWarning():
    if not (ADDON.getSetting("licence_warning_shown") == 'true'):
        dialog = xbmcgui.Dialog()
        ok = dialog.ok(translation(30405), translation(30410))
        if ok:
            ADDON.setSetting("licence_warning_shown", 'true')


def CreateBaseDirectory(content_type=None):
    if ADDON.getSetting('kids_password'):
        if ADDON.getSetting('streams_autoplay') == 'true':
            live_mode = 203
        else:
            live_mode = 123
        AddMenuEntry(translation(30329), 'cbeebies_hd', live_mode, icondir+'cbeebies_hd.png')
        AddMenuEntry(translation(30330), 'cbbc_hd', live_mode, icondir+'cbbc_hd.png')
        AddMenuEntry(translation(30331), 'cbeebies', 125, icondir+'cbeebies_hd.png')
        AddMenuEntry(translation(30332), 'cbbc', 125, icondir+'cbbc_hd.png')
        AddMenuEntry(translation(30333), 'p02pnn9d', 131, icondir+'cbeebies_hd.png')
        return

    if content_type == "video":
        ShowLicenceWarning()
        if ADDON.getSetting("menu_video_highlights") == 'true':
            AddMenuEntry(translation(30300), 106, icondir+'top_rated.png',
                         callb_kwargs=dict(highlights_url='iplayer'))
        if ADDON.getSetting("menu_video_channel_highlights") == 'true':
            AddMenuEntry(translation(30317), 109, icondir+'top_rated.png')
        if ADDON.getSetting("menu_video_az") == 'true':
            AddMenuEntry(translation(30302), 102, icondir+'lists.png')
        if ADDON.getSetting("menu_video_categories") == 'true':
            AddMenuEntry(translation(30303), 103, icondir+'lists.png')
        if ADDON.getSetting("menu_video_search") == 'true':
            AddMenuEntry(translation(30304), 104, icondir+'search.png',
                         callb_kwargs=dict(content_type='video'))
        if ADDON.getSetting("menu_video_live") == 'true':
            AddMenuEntry(translation(30305), 101, icondir+'tv.png')
        if ADDON.getSetting("menu_video_uhd_trial") == 'true':
            AddMenuEntry(translation(30335), 197, icondir+'tv.png')
        if ADDON.getSetting("menu_video_watching") == 'true':
            AddMenuEntry(translation(30306), 107, icondir+'favourites.png')
        if ADDON.getSetting("menu_video_added") == 'true':
            AddMenuEntry(translation(30307), 108, icondir+'favourites.png')
    elif content_type == "audio":
        if ADDON.getSetting("menu_radio_live") == 'true':
            AddMenuEntry(translation(30321), 113, icondir+'live.png')
        if ADDON.getSetting("menu_radio_az") == 'true':
            AddMenuEntry(translation(30302), 112, icondir+'lists.png')
        if ADDON.getSetting("menu_radio_categories") == 'true':
            AddMenuEntry(translation(30303), 114, icondir+'lists.png')
        if ADDON.getSetting("menu_radio_search") == 'true':
            AddMenuEntry(translation(30304), 104, icondir+'search.png', callb_kwargs=dict(content_type='audio'))
        if ADDON.getSetting("menu_radio_most_popular") == 'true':
            AddMenuEntry(translation(30301), 116, icondir+'popular.png')
        if ADDON.getSetting("menu_radio_added") == 'true':
            AddMenuEntry(translation(30307), 117, icondir+'favourites.png')
        """
        if ADDON.getSetting("menu_radio_following") == 'true':
            AddMenuEntry(translation(30334), 199, icondir+'favourites.png')
        """
    else:
        ShowLicenceWarning()
        if ADDON.getSetting("menu_video_highlights") == 'true':
            AddMenuEntry((translation(30323)+translation(30300)), 106, icondir+'top_rated.png',
                         callb_kwargs=dict(highlights_url='iplayer'))
        if ADDON.getSetting("menu_video_channel_highlights") == 'true':
            AddMenuEntry((translation(30323)+translation(30317)), 109,
                         icondir+'top_rated.png')
        if ADDON.getSetting("menu_video_az") == 'true':
            AddMenuEntry((translation(30323)+translation(30302)), 102,
                         icondir+'lists.png')
        if ADDON.getSetting("menu_video_categories") == 'true':
            AddMenuEntry((translation(30323)+translation(30303)), 103,
                         icondir+'lists.png')
        if ADDON.getSetting("menu_video_search") == 'true':
            AddMenuEntry((translation(30323)+translation(30304)), 104, icondir+'search.png',
                         callb_kwargs=dict(content_type='video'))
        if ADDON.getSetting("menu_video_live") == 'true':
            AddMenuEntry((translation(30323)+translation(30305)), 101,
                         icondir+'tv.png')
        if ADDON.getSetting("menu_video_uhd_trial") == 'true':
            AddMenuEntry((translation(30323)+translation(30335)), 197,
                         icondir+'tv.png')
        if ADDON.getSetting("menu_video_watching") == 'true':
            AddMenuEntry((translation(30323)+translation(30306)), 107,
                         icondir+'favourites.png')
        if ADDON.getSetting("menu_video_added") == 'true':
            AddMenuEntry((translation(30323)+translation(30307)), 'url', 108,
                         icondir+'favourites.png')

        if ADDON.getSetting("menu_radio_live") == 'true':
            AddMenuEntry((translation(30324)+translation(30321)), 113,
                         icondir+'live.png')
        if ADDON.getSetting("menu_radio_az") == 'true':
            AddMenuEntry((translation(30324)+translation(30302)), 112,
                         icondir+'lists.png')
        if ADDON.getSetting("menu_radio_categories") == 'true':
            AddMenuEntry((translation(30324)+translation(30303)), 114,
                         icondir+'lists.png')
        if ADDON.getSetting("menu_radio_search") == 'true':
            AddMenuEntry((translation(30324)+translation(30304)), 104, icondir+'search.png',
                         callb_kwargs=dict(content_type='audio'))
        if ADDON.getSetting("menu_radio_most_popular") == 'true':
            AddMenuEntry((translation(30324)+translation(30301)), 116,
                         icondir+'popular.png')
        if ADDON.getSetting("menu_radio_added") == 'true':
            AddMenuEntry((translation(30324)+translation(30307)), 117,
                         icondir+'favourites.png')
        if ADDON.getSetting("menu_radio_following") == 'true':
            AddMenuEntry((translation(30324)+translation(30334)), 199,
                         icondir+'favourites.png')


class ProgressDlg(xbmcgui.DialogProgressBG):
    def __init__(self, heading, msg=''):
        super().__init__()
        super().create(heading, msg)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()


def kodi_version():
    vers = getattr(kodi_version, '_kodi_vers_', None)
    if vers is None:
        vers_code = xbmc.getInfoLabel('System.BuildVersionCode')
        kodi_version._kodi_vers_ = vers = tuple((int(v) for v in vers_code.split('.')))
    return vers
