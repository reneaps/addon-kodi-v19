#####################################################################
# -*- coding: utf-8 -*-
#####################################################################
# Addon : FilmestorrentBrasil
# By AddonBrasil - 08/08/2020
# Atualizado (3.1.9) - 15/07/2026
# Atualizado (3.2.0) - 25/08/2026
# Atualizado (3.2.1) - 25/08/2026
# Atualizado (3.2.2) - 31/08/2026
# Atualizado (3.2.3) - 03/09/2026
# Atualizado (3.2.4) - 12/09/2026
# Atualizado (3.2.5) - 27/09/2026
# Atualizado (3.2.6) - 27/09/2026
# Atualizado (3.2.7) - 03/10/2026
# Atualizado (3.2.8) - 03/10/2026
# Atualizado (3.2.9) - 03/10/2026
# Atualizado (3.3.0) - 28/10/2026
# Atualizado (3.3.1) - 13/12/2026 - marcação de assistido (filme/série/episódio)
#####################################################################

import ast
import base64
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import urllib
import urllib.parse

import requests
import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs
from bs4 import BeautifulSoup

addon_id  = 'plugin.video.filmestorrentbrasil'
selfAddon = xbmcaddon.Addon(id=addon_id)
addon = xbmcaddon.Addon()
_handle = int(sys.argv[1])
full_version_info = xbmc.getInfoLabel('System.BuildVersion')
baseversion = full_version_info.split(".")
installed_version = int(baseversion[0])

addonfolder = selfAddon.getAddonInfo('path')
version     = selfAddon.getAddonInfo('version')
artfolder   = addonfolder + '/resources/media/'
fanart      = addonfolder + '/fanart.png'
base        = 'https://starckfilmes-v28.com'

############################################################################################################

def log(message):
        xbmc.log('[plugin.video.filmestorrentbrasil] ' + str(message), xbmc.LOGINFO)

def to_text(value):
        """Converte bytes/repr de bytes em texto e remove espacos extras."""
        if isinstance(value, bytes):
                return value.decode('utf-8', 'replace').strip()
        value = str(value or '').strip()
        if len(value) > 2 and value[0] == 'b' and value[1] in "'\"" and value.endswith(value[1]):
                try:
                        return ast.literal_eval(value).decode('utf-8', 'replace').strip()
                except Exception:
                        return value[2:-1].strip()
        return value

def quote_param(value):
        return urllib.parse.quote(to_text(value), safe='')

def absolute_url(url):
        url = to_text(url)
        if url.startswith('//'):
                return 'http:' + url
        if url.startswith('/'):
                return base + url
        return url

def clean_magnet(value):
        """Normaliza um magnet que pode vir cru, com &amp; ou percent-encoded."""
        value = to_text(value)
        if not value:
                return ''
        value = value.replace('&amp;', '&')
        value = urllib.parse.unquote(value)
        if not value.lower().startswith('magnet:'):
                return ''
        return value

def is_magnet(value):
        return bool(clean_magnet(value))

def episode_magnet_key(target):
        """Identificador estavel do torrent de um episodio (infohash)."""
        magnet = clean_magnet(target)
        match = re.search(r'btih:([0-9a-zA-Z]+)', magnet)
        if match:
                return match.group(1).lower()
        return hashlib.md5(to_text(target).encode('utf-8')).hexdigest()

def episode_identity(tag, target):
        """Identifica o episodio pelo link do site, evitando colisoes de torrent."""
        raw = to_text(tag.get('href', '')) or to_text(tag.get('data-u', ''))
        if raw:
                return hashlib.sha1(raw.encode('utf-8')).hexdigest()
        return episode_magnet_key(target)

def watched_file_path():
        try:
                profile = xbmcvfs.translatePath(selfAddon.getAddonInfo('profile'))
        except Exception:
                profile = ''
        return os.path.join(profile, 'watched.json')

def series_key(url):
        """Chave estavel da serie (caminho), sobrevivendo a troca de dominio do site."""
        value = to_text(url)
        try:
                parsed = urllib.parse.urlparse(value)
                path = parsed.path or ''
                if parsed.query:
                        path += '?' + parsed.query
                return path or value
        except Exception:
                return value

def load_watched():
        data = {'series': {}, 'movies': {}}
        try:
                with open(watched_file_path(), 'r', encoding='utf-8') as fh:
                        loaded = json.load(fh)
                if isinstance(loaded, dict):
                        if isinstance(loaded.get('series'), dict):
                                data['series'] = loaded['series']
                        if isinstance(loaded.get('movies'), dict):
                                data['movies'] = loaded['movies']
        except Exception:
                pass
        return data

def save_watched(data):
        path = watched_file_path()
        try:
                folder = os.path.dirname(path)
                if folder and not os.path.isdir(folder):
                        os.makedirs(folder, exist_ok=True)
                temp = path + '.tmp'
                with open(temp, 'w', encoding='utf-8') as fh:
                        json.dump(data, fh, ensure_ascii=False)
                os.replace(temp, path)
        except Exception as exc:
                log('watched save error: %s' % exc)

_NATIVE_WATCHED_HASHES = None

def _normalize_infohash(value):
        """Normaliza infohash hex (40) ou base32 (32) para hex minusculo."""
        value = to_text(value).lower()
        if re.fullmatch(r'[0-9a-f]{40}', value):
                return value
        if re.fullmatch(r'[2-7a-z]{32}', value):
                try:
                        import base64 as _b64
                        return _b64.b32decode(value.upper()).hex()
                except Exception:
                        return ''
        return ''

def _elementum_watched_hashes():
        """Infohashes do historico do Elementum (http://127.0.0.1:65220/history)."""
        hashes = set()
        try:
                response = requests.get('http://127.0.0.1:65220/history', timeout=3)
                payload = response.json() or {}
        except Exception:
                return hashes
        for item in payload.get('items') or []:
                path = to_text(item.get('path', '')) if isinstance(item, dict) else ''
                match = re.search(r'infohash=([0-9a-zA-Z]+)', path)
                if match:
                        normalized = _normalize_infohash(match.group(1))
                        if normalized:
                                hashes.add(normalized)
        return hashes

def _kodi_db_watched_hashes():
        """Infohashes com playCount > 0 no banco de videos do Kodi (MyVideos*.db)."""
        hashes = set()
        try:
                import sqlite3
                dbdir = xbmcvfs.translatePath('special://database/')
                candidates = []
                for fname in os.listdir(dbdir):
                        if fname.startswith('MyVideos') and fname.endswith('.db'):
                                candidates.append(os.path.join(dbdir, fname))
                if not candidates:
                        return hashes
                candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
                dbpath = candidates[0]
                query = 'SELECT strFilename FROM files WHERE playCount > 0'
                con = sqlite3.connect('file:%s?mode=ro' % dbpath, uri=True, timeout=2)
                try:
                        rows = con.execute(query).fetchall()
                finally:
                        con.close()
        except Exception:
                return hashes
        for row in rows or []:
                decoded = urllib.parse.unquote(to_text(row[0]))
                for match in re.finditer(r'(?:btih:|infohash=)([0-9a-zA-Z]+)', decoded):
                        normalized = _normalize_infohash(match.group(1))
                        if normalized:
                                hashes.add(normalized)
        return hashes

def native_watched_hashes():
        """Cache (por invocacao do plugin) dos hashes ja assistidos fora do addon."""
        global _NATIVE_WATCHED_HASHES
        if _NATIVE_WATCHED_HASHES is None:
                hashes = set()
                try:
                        hashes.update(_elementum_watched_hashes())
                except Exception:
                        pass
                try:
                        hashes.update(_kodi_db_watched_hashes())
                except Exception:
                        pass
                _NATIVE_WATCHED_HASHES = hashes
        return _NATIVE_WATCHED_HASHES

def update_series_watched(series_url, episodes):
        """Atualiza a lista de episodios conhecidos e retorna (assistidos, total)."""
        data = load_watched()
        series = data['series'].setdefault(series_key(series_url), {})
        saved = series.get('episodes') or {}
        # O link do site pode mudar; o infohash do magnet e estavel e serve de fallback.
        watched_by_magnet = {}
        for entry in saved.values():
                magnet = to_text(entry.get('magnet'))
                if entry.get('watched') and magnet:
                        watched_by_magnet[magnet] = 1
        # Importa o historico nativo: episodios ja reproduzidos via Elementum
        # ou com playCount no banco do Kodi aparecem assistidos sem depender
        # de o watched.json ter sido alimentado na epoca.
        native = native_watched_hashes()
        current = {}
        watched_count = 0
        for item in episodes or []:
                key = to_text(item.get('key'))
                if not key:
                        continue
                magnet = episode_magnet_key(item.get('target', ''))
                previous = saved.get(key) or {}
                if 'choice' in previous:
                        # Decisao manual do usuario (marcar/desmarcar) tem prioridade
                        # sobre a importacao automatica do historico.
                        watched = 1 if previous.get('choice') else 0
                else:
                        watched = 1 if previous.get('watched') else 0
                        if not watched and magnet and watched_by_magnet.get(magnet):
                                watched = 1
                        normalized = _normalize_infohash(magnet)
                        if not watched and normalized and normalized in native:
                                watched = 1
                if watched:
                        watched_count += 1
                entry = {
                        'watched': watched,
                        'title': to_text(item.get('title')),
                        'magnet': magnet,
                }
                if 'choice' in previous:
                        entry['choice'] = previous['choice']
                current[key] = entry
        series['episodes'] = current
        series['total'] = len(current)
        save_watched(data)
        return watched_count, len(current)

def episode_watched(series_url, key, data=None):
        if not series_url or not key:
                return False
        data = data or load_watched()
        episodes = (data['series'].get(series_key(series_url)) or {}).get('episodes') or {}
        return bool((episodes.get(key) or {}).get('watched'))

def set_episode_watched(series_url, key, title='', watched=1, magnet='', manual=False):
        if not series_url or not key:
                return
        data = load_watched()
        series = data['series'].setdefault(series_key(series_url), {})
        episodes = series.setdefault('episodes', {})
        entry = episodes.get(key) or {}
        entry['watched'] = 1 if watched else 0
        if title:
                entry['title'] = to_text(title)
        if magnet:
                entry['magnet'] = magnet
        if manual:
                entry['choice'] = entry['watched']
        elif watched:
                entry.pop('choice', None)
        episodes[key] = entry
        series['total'] = len(episodes)
        save_watched(data)

def set_series_watched(series_url, watched_keys):
        """Marca apenas os episodios informados como assistidos."""
        if not series_url:
                return
        data = load_watched()
        series = data['series'].setdefault(series_key(series_url), {})
        episodes = series.setdefault('episodes', {})
        wanted = set(watched_keys or [])
        for key, entry in episodes.items():
                entry['watched'] = 1 if key in wanted else 0
                entry['choice'] = entry['watched']
        series['total'] = len(episodes)
        save_watched(data)

def movie_watched(movie_url, data=None):
        if not movie_url:
                return False
        data = data or load_watched()
        movies = data.get('movies') or {}
        entry = movies.get(series_key(movie_url)) or {}
        if 'choice' in entry:
                return bool(entry.get('choice'))
        if entry.get('watched'):
                return True
        normalized = _normalize_infohash(entry.get('magnet', ''))
        return bool(normalized and normalized in native_watched_hashes())

def set_movie_watched(movie_url, title='', watched=1, magnet='', manual=False):
        if not movie_url:
                return
        data = load_watched()
        movies = data.setdefault('movies', {})
        entry = movies.get(series_key(movie_url)) or {}
        entry['watched'] = 1 if watched else 0
        if title:
                entry['title'] = to_text(title)
        if magnet:
                entry['magnet'] = magnet
        if manual:
                entry['choice'] = entry['watched']
        elif watched:
                entry.pop('choice', None)
        movies[series_key(movie_url)] = entry
        save_watched(data)

def set_series_all_watched(series_url, watched=1):
        """Marca/desmarca todos os episodios conhecidos da serie."""
        if not series_url:
                return
        data = load_watched()
        series = data['series'].setdefault(series_key(series_url), {})
        episodes = series.setdefault('episodes', {})
        for entry in episodes.values():
                entry['watched'] = 1 if watched else 0
                entry['choice'] = entry['watched']
        series['total'] = len(episodes)
        save_watched(data)

def apply_watched_overlay(listitem, info_tag, watched):
        """Sinaliza 'assistido' do jeito que os temas do Kodi esperam.

        playcount sozinho nao basta: em listagens de plugin o Kodi nao
        deriva ListItem.Overlay do playcount, e as visoes Poster/Parede
        exibem $INFO[ListItem.Overlay] quando PlayCount > 0 (vazio =
        sem marca). Por isso emitimos os tres sinais: setPlaycount
        (InfoTagVideo, docs v20+), overlay (setOverlay nos docs v22+ /
        infolabel 'overlay' legado) e as propriedades de episodios.
        """
        is_watched = 1 if watched else 0
        try:
                info_tag.setPlaycount(is_watched)
        except Exception:
                pass
        try:
                icon = xbmcgui.ICON_OVERLAY_WATCHED if is_watched else xbmcgui.ICON_OVERLAY_UNWATCHED
        except Exception:
                icon = 5 if is_watched else 4
        try:
                if hasattr(listitem, 'setOverlay'):
                        listitem.setOverlay(icon)
                else:
                        listitem.setInfo('Video', {'overlay': icon})
        except Exception:
                pass
        return is_watched

def _playback_progress():
        """Acompanha a reproducao atual e retorna (maior razao assistida, segundos tocados).

        Nao aborta se o arquivo em reproducao mudar: via Elementum o
        caminho legitimo muda de plugin:// para o stream local
        (http://127.0.0.1:...), e essa troca derrubava a marcacao.
        Tolera ate 10s seguidos sem reproducao (buffer do torrent)
        antes de considerar que a reproducao terminou.
        """
        player = xbmc.Player()
        monitor = xbmc.Monitor()

        def _is_playing():
                try:
                        return bool(player.isPlayingVideo())
                except Exception:
                        try:
                                return bool(player.isPlaying())
                        except Exception:
                                return False

        started = False
        for _ in range(300):
                if monitor.abortRequested():
                        return 0.0, 0
                if _is_playing():
                        started = True
                        break
                if monitor.waitForAbort(1):
                        return 0.0, 0
        if not started:
                return 0.0, 0

        max_ratio = 0.0
        elapsed = 0
        stopped_for = 0
        while not monitor.abortRequested():
                if _is_playing():
                        stopped_for = 0
                        elapsed += 1
                        try:
                                total = player.getTotalTime()
                                if total:
                                        ratio = player.getTime() / float(total)
                                        if ratio > max_ratio:
                                                max_ratio = ratio
                        except Exception:
                                pass
                else:
                        stopped_for += 1
                        if stopped_for >= 10:
                                break
                if monitor.waitForAbort(1):
                        break
        return max_ratio, elapsed

def _should_mark_watched(ratio, elapsed):
        """90% assistido marca; sem duracao conhecida, 5 min tocados marca."""
        return ratio >= 0.9 or (ratio == 0.0 and elapsed >= 300)

def _refresh_container():
        try:
                xbmc.executebuiltin('Container.Refresh')
        except Exception:
                pass

def mark_watched_after_playback(series_url, key, title, magnet=''):
        """Aguarda o fim da reproducao e marca o episodio apos 90% assistido."""
        if not series_url or not key:
                return
        ratio, elapsed = _playback_progress()
        if _should_mark_watched(ratio, elapsed):
                set_episode_watched(series_url, key, title, 1, magnet)
                _refresh_container()

def mark_movie_watched_after_playback(movie_url, title, magnet=''):
        """Aguarda o fim da reproducao e marca o filme apos 90% assistido."""
        if not movie_url:
                return
        ratio, elapsed = _playback_progress()
        if _should_mark_watched(ratio, elapsed):
                set_movie_watched(movie_url, title, 1, magnet)
                _refresh_container()

def toggle_movie_watched(movie_url, title=''):
        """Alterna filme entre assistido/nao assistido (menu de contexto)."""
        if not movie_url:
                return
        set_movie_watched(movie_url, title, 0 if movie_watched(movie_url) else 1, manual=True)
        _refresh_container()

def toggle_episode_watched(series_url, key, title=''):
        """Alterna episodio entre assistido/nao assistido (menu de contexto)."""
        if not series_url or not key:
                return
        set_episode_watched(series_url, key, title, 0 if episode_watched(series_url, key) else 1, manual=True)
        _refresh_container()

def toggle_series_watched(series_url, title=''):
        """Alterna a serie inteira: se todos assistidos, desmarca todos; senao marca todos."""
        if not series_url:
                return
        try:
                plot = sinopse(series_url)
                watched, total = update_series_watched(series_url, plot.get('episodes') or [])
        except Exception:
                watched, total = 0, 0
        if not total:
                data = load_watched()
                episodes = (data['series'].get(series_key(series_url)) or {}).get('episodes') or {}
                total = len(episodes)
                watched = sum(1 for entry in episodes.values() if entry.get('watched'))
        set_series_all_watched(series_url, 0 if total and watched >= total else 1)
        _refresh_container()

def elementum_url(value):
        magnet = clean_magnet(value)
        if not magnet:
                return None
        encoded = urllib.parse.quote(magnet, safe='')
        return 'plugin://plugin.video.elementum/play?uri=' + encoded

def magnet_title(magnet):
        try:
                query = urllib.parse.urlparse(magnet).query
                name = urllib.parse.parse_qs(query).get('dn', [''])[0]
                return name[:50]
        except Exception:
                return ''

def start_playback(name, url2Play, iconimage):
        playlist = xbmc.PlayList(1)
        playlist.clear()

        listitem = xbmcgui.ListItem(name, path=url2Play)
        listitem.setProperty('IsPlayable', 'true')
        listitem.setArt({'icon': iconimage, 'thumb': iconimage})

        if 'm3u8' in url2Play:
                listitem.setMimeType('application/x-mpegURL')
                listitem.setProperty('inputstream', 'inputstream.hls')
                listitem.setContentLookup(False)
                playlist.add(url2Play, listitem)
                xbmc.Player().play(playlist)
                return

        listitem.setPath(url2Play)
        if int(installed_version) > 18:
                info_tag = listitem.getVideoInfoTag()
                info_tag.setMediaType('video')
                info_tag.setTitle(name.split('|')[0])
                listitem.setArt({'fanart': iconimage})
        else:
                listitem.setProperty('fanart_image', fanart)
                listitem.setInfo(type='Video', infoLabels={'title': name})

        playlist.add(url2Play, listitem)
        xbmc.Player().play(playlist)

############################################################################################################

def menuPrincipal():
        addDir('Categorias'                 , base                          ,   10, artfolder + 'categorias.png')
        addDir('Lançamentos'                , base + '/?year=2026'          ,   20, artfolder + 'new.png')
        addDir('Filmes'                     , base + '/?type=filme'         ,   20, artfolder + 'filmes.png')
        addDir('Seriados'                   , base + '/?type=s%C3%A9rie'    ,   25, artfolder + 'series.png')
        addDir('Pesquisa Series'            , '--'                          ,   30, artfolder + 'pesquisa.png')
        addDir('Pesquisa Filmes'            , '--'                          ,   35, artfolder + 'pesquisa.png')
        #addDir('Configurações'              , base                          ,  999, artfolder + 'config.png', 1, False)

        setViewMenu()

def getCategorias(url):
        link = openURL(url)
        soup = BeautifulSoup(link, 'html.parser')
        try:
                generos = soup('nav')[0]('li')
                categorias = generos[1]('a')
        except Exception:
                xbmcgui.Dialog().ok('FilmestorrentBrasil', 'Não foi possível ler as categorias.')
                return

        for categoria in categorias:
                titC = categoria.text
                urlC = absolute_url(categoria.get('href', ''))
                imgC = artfolder + limpa(titC) + '.png'
                addDir(titC, urlC, 20, imgC)

        setViewMenu()

def getFilmes(name,url,iconimage):
        log('L77 - ' + str(url))
        link = openURL(url)
        soup = BeautifulSoup(link, "html.parser")
        conteudo = soup('div',{'class':'home post-catalog'})
        if not conteudo:
                xbmcgui.Dialog().ok('FilmestorrentBrasil', 'Não foi possível ler a lista de filmes.')
                xbmcplugin.endOfDirectory(int(sys.argv[1]))
                return
        filmes = conteudo[0]('div',{'class':'item'})

        totF = len(filmes)
        watched_data = load_watched()

        for filme in filmes:
                try:
                        urlF = absolute_url(filme('a')[0]['href'])
                        titF = filme('a')[1].text.strip()
                        imgF = filme('div',{'class':'post-image-sub'})[0].get('data-bk')
                        plot = sinopse(urlF)
                        year = plot.get('year')
                        if year:
                                titF = '%s (%s)' % (titF, year)
                        if "Temporada" in titF:
                                watched, total_eps = update_series_watched(urlF, plot.get('episodes') or [])
                                addDirF(titF, urlF, 27, imgF, plot, True, totF, watched=watched, total_episodes=total_eps)
                        else:
                                addDirF(titF, urlF, 100, imgF, plot, False, totF,
                                        watched=1 if movie_watched(urlF, watched_data) else 0)
                except Exception:
                        pass

        xbmcplugin.setContent(handle=int(sys.argv[1]), content='movies')

        try:
                proxima = re.findall(r'<div class="prev-active"><a href="(.*?)">.*?</a></div>', str(soup), re.S)
                if proxima:
                        addDir('Próxima Página >>', absolute_url(proxima[-1]), 20, artfolder + 'proxima.png')
        except Exception:
                pass

def getSeries(name,url,iconimage):
        log('L116 - ' + str(url))
        link = openURL(url)
        soup = BeautifulSoup(link, "html.parser")
        conteudo = soup('div', {'class':'home post-catalog'})
        if not conteudo:
                xbmcgui.Dialog().ok('FilmestorrentBrasil', 'Não foi possível ler a lista de séries.')
                xbmcplugin.endOfDirectory(int(sys.argv[1]))
                return
        filmes = conteudo[0]('div', {'class':'item'})

        totF = len(filmes)

        for filme in filmes:
                try:
                        urlF = absolute_url(filme('a')[0]['href'])
                        titF = filme('a')[1].text.strip()
                        imgF = filme('div',{'class':'post-image-sub'})[0].get('data-bk')
                        plot = sinopse(urlF)
                        watched, total_eps = update_series_watched(urlF, plot.get('episodes') or [])
                        addDirF(titF, urlF, 27, imgF, plot, True, totF, watched=watched, total_episodes=total_eps)
                except Exception:
                        pass

        xbmcplugin.setContent(handle=int(sys.argv[1]), content='tvshows')

        try:
                proxima = re.findall(r'<div class="prev-active"><a href="(.*?)">.*?</a></div>', str(soup), re.S)
                if proxima:
                        addDir('Próxima Página >>', absolute_url(proxima[-1]), 25, artfolder + 'proxima.png')
        except Exception:
                pass

def getTemporadas(name,url,iconimage):
        log('L148 - ' + str(url))
        html = openURL(url)
        soup = BeautifulSoup(html, 'html.parser')
        conteudo = soup('div', {'id':'seasons'})
        if not conteudo:
                xbmcgui.Dialog().ok('FilmestorrentBrasil', 'Não foi possível ler as temporadas desta série.')
                return
        seasons = conteudo[0]('div', {'class': 'se-c'})
        totF = len(seasons)
        urlF = url
        for i in range(1, totF + 1):
                addDir(str(i) + "ª Temporada", urlF, 27, iconimage, totF, True)

        xbmcplugin.setContent(_handle, content='seasons')

def decode_episode_url(tag):
        href = to_text(tag.get('href', ''))
        if is_magnet(href):
                return clean_magnet(href)
        data_u = to_text(tag.get('data-u', ''))
        if data_u:
                return clean_magnet(data_u[::3])
        if not href:
                return ''
        try:
                ids = unshuffle_string(href.split('=')[-1])
                decoded = base64.b64decode(ids + '=' * (-len(ids) % 4))
                return clean_magnet(decoded)
        except Exception:
                return ''

def extract_episodes(soup, series_name=''):
        episodes = []

        epsodios = soup.select_one('.epsodios')
        if epsodios:
                links = epsodios.select('p a')
                labels = epsodios.select('p strong')
                for index, tag in enumerate(links):
                        target = decode_episode_url(tag)
                        if not target:
                                continue
                        label = to_text(labels[index].get_text(' ', strip=True)) if index < len(labels) else ''
                        if label and series_name:
                                title = series_name + ' > ' + label
                        elif label:
                                title = label
                        elif series_name:
                                title = series_name + ' Completa'
                        else:
                                title = 'Completa'
                        episodes.append({
                                'key': episode_identity(tag, target),
                                'title': title,
                                'target': target,
                        })

        btn_down = soup.select_one('.btn-down')
        if btn_down:
                links = btn_down.select('span a')
                for tag in links:
                        target = decode_episode_url(tag)
                        if not target:
                                continue
                        label = to_text(tag.get_text(' ', strip=True))
                        if label and series_name:
                                title = series_name + ' > ' + label
                        elif label:
                                title = label
                        elif series_name:
                                title = series_name + ' Completa'
                        else:
                                title = 'Completa'
                        episodes.append({
                                'key': episode_identity(tag, target),
                                'title': title,
                                'target': target,
                        })

        return episodes

def getEpisodios(name, url, iconimage):
        log('L168 - ' + str(url))
        link = openURL(url)
        soup = BeautifulSoup(link, 'html.parser')

        plot = {'plot': '', 'year': 0, 'genre': [], 'titleoriginal': ''}
        try:
                imgF = soup.select_one('.capa-img div')['data-bk']
        except Exception:
                imgF = iconimage or ''

        try:
                plot_text = soup.select('.sinopse > span:nth-child(2)')[0].text
                year = soup.select('.post-description > p:nth-child(4) > span:nth-child(2)')[0].text
                genre = soup.select('.post-description > p:nth-child(6) > span:nth-child(2)')[0].text
                name_ori = soup.select('.post-description > p:nth-child(3) > span:nth-child(2)')[0].text
                if ',' in genre:
                        genre = [item.strip() for item in genre.split(',') if item.strip()]
                else:
                        genre = [genre.strip()]
                if '-' in year:
                        year = year.split('-')[0]
                plot = {
                        'plot': plot_text.strip(),
                        'year': int(year),
                        'genre': genre,
                        'titleoriginal': name_ori.strip(),
                }
        except Exception:
                pass

        episodes = extract_episodes(soup, name)
        update_series_watched(url, episodes)
        watched_data = load_watched()

        for episode in episodes:
                watched = 1 if episode_watched(url, episode['key'], watched_data) else 0
                addDirF(episode['title'], episode['target'], 110, imgF, plot, False, len(episodes),
                        watched=watched, serie=url, epkey=episode['key'])

        if not episodes:
                xbmcgui.Dialog().ok('FilmestorrentBrasil', 'Nenhum episódio ou fonte de download foi encontrado.')

        xbmcplugin.setContent(_handle, content='episodes')

def pesquisa():
        keyb = xbmc.Keyboard('', 'Pesquisar Filmes')
        keyb.doModal()

        if (keyb.isConfirmed()):
                texto    = keyb.getText()
                pesquisa = urllib.parse.quote(texto)
                url      = base + '/?s=%s' % str(pesquisa)

                hosts = []
                link = openURL(url)
                soup = BeautifulSoup(link, "html.parser")
                conteudo = soup('div',{'class':'home post-catalog'})
                if not conteudo:
                        return hosts
                filmes = conteudo[0]('div',{'class':'item'})

                for filme in filmes:
                        try:
                                urlF = absolute_url(filme('a')[0]['href'])
                                year = filme('span', {'class':'footer-year'})[0].text
                                titF = filme('a')[0]['title'] + " - " + year
                                imgF = filme('div', {'class':'post-image-sub'})[0].get('data-bk')
                                hosts.append([urlF, titF, imgF])
                        except Exception:
                                pass

                return hosts

def doPesquisaSeries():
        a = pesquisa()
        if a is None : return
        totF = len(a)
        plot = []
        plot = ({'plot':'','year':0,'genre':['A','B'],'titleoriginal':''})
        watched_data = load_watched()
        for urlF, titF, imgF in a:
                if "Temporada" in titF:
                        item_plot = sinopse(urlF)
                        watched, total_eps = update_series_watched(urlF, item_plot.get('episodes') or [])
                        addDirF(titF, urlF, 27, imgF, item_plot, True, totF, watched=watched, total_episodes=total_eps)
                else:
                        addDirF(titF, urlF, 100, imgF, plot, False, totF,
                                watched=1 if movie_watched(urlF, watched_data) else 0)

        xbmcplugin.setContent(handle=int(sys.argv[1]), content='tvshows')

def doPesquisaFilmes():
        a = pesquisa()
        if a is None : return
        totF = len(a)
        plot = []
        plot = ({'plot':'','year':0,'genre':['A','B'],'titleoriginal':''})
        watched_data = load_watched()
        for urlF, titF, imgF in a:
                if "Temporada" in titF:
                        item_plot = sinopse(urlF)
                        watched, total_eps = update_series_watched(urlF, item_plot.get('episodes') or [])
                        addDirF(titF, urlF, 27, imgF, item_plot, True, totF, watched=watched, total_episodes=total_eps)
                else:
                        addDirF(titF, urlF, 100, imgF, plot, False, totF,
                                watched=1 if movie_watched(urlF, watched_data) else 0)

        setViewFilmes()

def player(name,url,iconimage):
        log('L299 - ' + str(url))
        mensagemprogresso = xbmcgui.DialogProgress()
        mensagemprogresso.create('FilmestorrentBrasil', 'Obtendo Fontes para ' + name + ' Por favor aguarde...')
        mensagemprogresso.update(0)

        titsT = []
        idsT = []

        link = openURL(url)
        soup = BeautifulSoup(link, "html.parser")
        conteudo = soup("div",{"class":"container"})
        if len(conteudo) < 2:
                mensagemprogresso.close()
                xbmcgui.Dialog().ok('FilmestorrentBrasil', 'Não foi possível ler a página deste filme.')
                return
        buttons = conteudo[1]("div",{"class":"buttons-content"})
        links=[]
        for i in buttons:
                if '91A89222EFDC' in str(i):
                        links.append(i)
                elif 'data-u' in str(i):
                        links.append(i)
                elif 'xid' in str(i):
                        links.append(i)

        n = 1

        for link in links:
                if 'xid' in str(link) :
                        urlF = link.a['href']
                        ids = unshuffle_string(urlF.split('=')[-1])
                        urlVideo = clean_magnet(base64.b64decode(ids + '=' * (-len(ids) % 4)))
                        log('L331 - ' + str(urlVideo))
                        if urlVideo:
                                titS = magnet_title(urlVideo) or link.text.replace('\n', '')
                                n = n + 1
                                titsT.append(titS)
                                idsT.append(urlVideo)
                elif '91A89222EFDC' in str(link):
                        fxID = link.a['href'][::-1]
                        urlVideo = clean_magnet(base64.b64decode(fxID))
                        if urlVideo:
                                titS = "Server_" + str(n)
                                n = n + 1
                                titsT.append(titS)
                                idsT.append(urlVideo)
                elif 'data-u' in str(link):
                        urlF = link.a['data-u'][::3]
                        if not urlF:
                                ids = link.a['href'].split("=")[-1]
                                urlF = base64.b64decode(ids + '=' * (-len(ids) % 4))
                        urlVideo = clean_magnet(urlF)
                        log('L352 - ' + str(urlVideo))
                        if urlVideo:
                                titS = magnet_title(urlVideo) or link.text.replace('\n', '')
                                n = n + 1
                                titsT.append(titS)
                                idsT.append(urlVideo)

        if not titsT:
                mensagemprogresso.close()
                xbmcgui.Dialog().ok('FilmestorrentBrasil', 'Nenhuma fonte encontrada para este título.')
                return

        index = xbmcgui.Dialog().select('Selecione uma das opcoes :', titsT)

        if index == -1:
                mensagemprogresso.close()
                return

        urlVideo = idsT[int(index)]
        log('L372 - ' + str(urlVideo))

        mensagemprogresso.update(50, 'Resolvendo fonte para ' + name + ' Por favor aguarde...')

        url2Play = elementum_url(urlVideo)
        if not url2Play:
                mensagemprogresso.close()
                xbmcgui.Dialog().ok('Erro:', 'Fonte inválida para este título.')
                return

        mensagemprogresso.update(75, 'Abrindo Sinal para ' + name + ' Por favor aguarde...')

        start_playback(name, url2Play, iconimage)

        mensagemprogresso.update(100)
        mensagemprogresso.close()

        mark_movie_watched_after_playback(url, name, episode_magnet_key(urlVideo))

        return True

def player_series(name,url,iconimage,serie=None,epkey=None):
        log('L460 - ' + str(url))
        mensagemprogresso = xbmcgui.DialogProgress()
        mensagemprogresso.create('FilmestorrentBrasil', 'Obtendo Fontes para ' + name + ' Por favor aguarde...')
        mensagemprogresso.update(0)

        mensagemprogresso.update(50, 'Resolvendo fonte para ' + name + ' Por favor aguarde...')

        url2Play = elementum_url(url)
        if not url2Play:
                mensagemprogresso.close()
                xbmcgui.Dialog().ok('FilmestorrentBrasil', 'Fonte inválida ou removida.')
                return

        log('L478 - ' + str(url2Play))

        mensagemprogresso.update(75, 'Abrindo Sinal para ' + name + ' Por favor aguarde...')

        start_playback(name, url2Play, iconimage)

        mensagemprogresso.update(100)
        mensagemprogresso.close()

        mark_watched_after_playback(serie, epkey, name, episode_magnet_key(url))

        return True

############################################################################################################

def openConfig():
        selfAddon.openSettings()
        setViewMenu()
        xbmcplugin.endOfDirectory(int(sys.argv[1]))

def openURL(url):
        try:
                user_agent = "User-Agent: Mozilla/5.0"
                upgrade_requests = "Upgrade-Insecure-Requests: 1"

                if hasattr(sys, 'getandroidapilevel'):
                        sistema = "Android"
                else:
                        sistema = platform.system()

                if sistema == 'Windows':
                        result = subprocess.check_output(["curl", "--compressed", "-H", user_agent, "-H", upgrade_requests, url], shell=True)
                        return to_text(result)
                if sistema == "Android":
                        result = subprocess.run(["curl", "-H", user_agent, "-H", upgrade_requests, url], capture_output=True, text=True, encoding='UTF-8').stdout
                        if result:
                                return result

                headers = {
                        "Upgrade-Insecure-Requests": "1",
                        "User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:66.0) Gecko/20100101 Firefox/66.0"
                        }
                link = requests.get(url=url, headers=headers, timeout=30)
                link.raise_for_status()
                # O site declara UTF-8 no HTML, mas nao envia charset no cabecalho.
                return link.content.decode('utf-8', 'replace')
        except Exception as exc:
                log('openURL error (%s): %s' % (url, exc))
                return ''

def postURL(url):
        headers = {'Referer': base,
                'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                'Host': 'filmestorrentbrasil.com.br',
                'User-Agent': 'Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:66.0) Gecko/20100101 Firefox/66.0'
        }
        response = requests.post(url=url, data='', headers=headers)
        link=response.text
        return link

def addDir(name, url, mode, iconimage, total=1, pasta=True):
        u = sys.argv[0]+"?url="+urllib.parse.quote_plus(url)+"&mode="+str(mode)+"&name="+urllib.parse.quote_plus(name)+"&iconimage="+urllib.parse.quote_plus(iconimage)

        ok = True

        liz = xbmcgui.ListItem(label=name)

        if int(installed_version) > 18:
                info_tag = liz.getVideoInfoTag()
                info_tag.setMediaType('movie')
                info_tag.setTitle(name) #.split("|")[0])
                #xbmc.log('[plugin.video.filmestorrentbrasil] L605 - ' + str(name), xbmc.LOGINFO)
                liz.setArt({
                        'icon': iconimage,
                        'thumb': iconimage,
                        'fanart': fanart
                        })
                #liz.setProperty('IsPlayable', 'false')
        else:
                liz.setProperty('fanart_image', fanart)
                liz.setInfo(type = "Video", infoLabels = {"title": name})
                liz.setArt({'icon': iconimage, 'thumb': iconimage })

        ok = xbmcplugin.addDirectoryItem(handle=int(sys.argv[1]), url=u, listitem=liz, isFolder=pasta, totalItems=total)

        return ok

def addDirF(name,url,mode,iconimage,plot=None,pasta=False,total=1,watched=None,total_episodes=None,serie=None,epkey=None) :
        plot = plot or {}
        u  = sys.argv[0]+"?url="+urllib.parse.quote_plus(url)+"&mode="+str(mode)+"&name="+urllib.parse.quote_plus(name)+"&iconimage="+urllib.parse.quote_plus(iconimage)
        if serie:
                u += "&serie=" + urllib.parse.quote_plus(serie)
        if epkey:
                u += "&epkey=" + urllib.parse.quote_plus(epkey)

        ok = True

        # Assistido visivel em qualquer tema/visao: o tick nativo vem de
        # playcount+overlay (apply_watched_overlay); o prefixo no rotulo e
        # no titulo (InfoTag) e a garantia para visoes que nao desenham o
        # overlay ou exibem Title em vez de Label (ex.: Parede, Poster).
        try:
                _watched_all = int(total_episodes or 0) > 0 and int(watched or 0) >= int(total_episodes or 0)
        except Exception:
                _watched_all = False
        _is_watched_item = bool(watched) if mode in (100, 110) else _watched_all
        display_name = '[Visto] ' + name if _is_watched_item else name

        liz = xbmcgui.ListItem(label=display_name)

        if int(installed_version) > 18:
                info_tag = liz.getVideoInfoTag()
                if mode == 110:
                        info_tag.setMediaType('episode')
                elif mode == 27:
                        info_tag.setMediaType('tvshow')
                else:
                        info_tag.setMediaType('movie')
                if "|" in str(display_name) :
                        info_tag.setTitle(display_name.split("|")[0])
                else:
                        info_tag.setTitle(display_name)
                info_tag.setPlot(to_text(plot.get('plot', '')))
                try:
                        info_tag.setYear(int(plot.get('year') or 0))
                except Exception:
                        info_tag.setYear(0)
                genres = plot.get('genre') or []
                if isinstance(genres, str):
                        genres = [g.strip() for g in genres.split(',') if g.strip()]
                info_tag.setGenres(genres)
                info_tag.setOriginalTitle(to_text(plot.get('titleoriginal', '')))
                if mode == 27:
                        try:
                                total_eps = int(total_episodes or 0)
                        except Exception:
                                total_eps = 0
                        try:
                                watched_eps = int(watched or 0)
                        except Exception:
                                watched_eps = 0
                        if total_eps < 0:
                                total_eps = 0
                        if watched_eps < 0:
                                watched_eps = 0
                        apply_watched_overlay(liz, info_tag, _watched_all)
                        liz.setProperty('WatchedEpisodes', str(watched_eps))
                        liz.setProperty('TotalEpisodes', str(total_eps) if total_eps else '?')
                        liz.setProperty('UnWatchedEpisodes', str(max(total_eps - watched_eps, 0)) if total_eps else '?')
                        liz.setProperty('UnwatchedEpisodes', str(max(total_eps - watched_eps, 0)) if total_eps else '?')
                elif mode == 110:
                        apply_watched_overlay(liz, info_tag, watched)
                        liz.setProperty('WatchedEpisodes', '1' if watched else '0')
                        liz.setProperty('UnWatchedEpisodes', '0' if watched else '1')
                elif mode == 100:
                        apply_watched_overlay(liz, info_tag, watched)
                        liz.setProperty('WatchedEpisodes', '1' if watched else '0')
                liz.setArt({
                        'icon': iconimage,
                        'poster': iconimage,
                        'thumb': iconimage,
                        'fanart': iconimage
                        })
        else:
                liz.setProperty('fanart_image', fanart)
                liz.setInfo(type = "Video", infoLabels = {"title": display_name,
                        "playcount": 1 if _is_watched_item else 0,
                        "overlay": 5 if _is_watched_item else 4})
                liz.setArt({ 'icon': iconimage, 'thumb': iconimage})

        cmItems = []
        extra = ''
        if serie:
                extra += '&serie=' + quote_param(serie)
        if epkey:
                extra += '&epkey=' + quote_param(epkey)

        if mode == 100 and not pasta and not is_magnet(url):
                cmItems.append(('[COLOR red]Assistir Trailer[/COLOR]', 'RunPlugin(%s?name=%s&url=%s&iconimage=%s&mode=99)' % (sys.argv[0], quote_param(name), quote_param(url), quote_param(iconimage))))
        if not pasta and mode in (100, 110):
                cmItems.append(('[COLOR red]Assistir[/COLOR]', 'RunPlugin(%s?name=%s&url=%s&iconimage=%s&mode=%s%s)' % (sys.argv[0], quote_param(name), quote_param(url), quote_param(iconimage), mode, extra)))
        if mode == 100 and not pasta:
                cmItems.append(('[COLOR red]%s[/COLOR]' % ('Desmarcar como assistido' if watched else 'Marcar como assistido'),
                        'RunPlugin(%s?name=%s&url=%s&iconimage=%s&mode=120)' % (sys.argv[0], quote_param(name), quote_param(url), quote_param(iconimage))))
        if mode == 110 and not pasta and serie and epkey:
                cmItems.append(('[COLOR red]%s[/COLOR]' % ('Desmarcar como assistido' if watched else 'Marcar como assistido'),
                        'RunPlugin(%s?name=%s&url=%s&iconimage=%s&mode=121%s)' % (sys.argv[0], quote_param(name), quote_param(url), quote_param(iconimage), extra)))
        if mode == 27 and pasta:
                cmItems.append(('[COLOR red]%s[/COLOR]' % ('Desmarcar série como assistida' if _watched_all else 'Marcar série como assistida'),
                        'RunPlugin(%s?name=%s&url=%s&iconimage=%s&mode=122)' % (sys.argv[0], quote_param(name), quote_param(url), quote_param(iconimage))))

        if cmItems:
                liz.addContextMenuItems(cmItems, replaceItems=False)

        ok = xbmcplugin.addDirectoryItem(handle=int(sys.argv[1]), url=u, listitem=liz, isFolder=pasta, totalItems=total)

        return ok

def getInfo(url):
        link = openURL(url)
        match = re.search(r'<meta property="og:title" content="(.*?)"', str(link))
        if not match:
                return
        xbmc.executebuiltin('RunScript(script.extendedinfo,info=extendedinfo, name=%s)' % match.group(1))

def playTrailer(name, url,iconimage):
        log('L680 - ' + str(name))
        link = openURL(url)
        match = re.search(r'data-youtube-link=https:\/\/www\.youtube\.com\/embed\/([\w-]+)', str(link))

        if not match:
                addonname = xbmcaddon.Addon().getAddonInfo('name')
                xbmcgui.Dialog().ok(addonname, 'Trailer não disponível!')
                return

        xbmc.executebuiltin('RunPlugin(plugin://plugin.video.youtube/play/?video_id=%s)' % match.group(1))

def setViewMenu() :
        xbmcplugin.setContent(int(sys.argv[1]), 'episodes')

        try:
                opcao = selfAddon.getSetting('menuVisu') or '0'
        except Exception:
                opcao = '0'

        if   opcao == '0': xbmc.executebuiltin("Container.SetViewMode(54)")
        elif opcao == '1': xbmc.executebuiltin("Container.SetViewMode(51)")
        elif opcao == '2': xbmc.executebuiltin("Container.SetViewMode(500)")

def setViewFilmes() :
        xbmcplugin.setContent(int(sys.argv[1]), 'movies')

        try:
                opcao = selfAddon.getSetting('filmesVisu') or '2'
        except Exception:
                opcao = '2'

        if   opcao == '0': xbmc.executebuiltin("Container.SetViewMode(50)")
        elif opcao == '1': xbmc.executebuiltin("Container.SetViewMode(51)")
        elif opcao == '2': xbmc.executebuiltin("Container.SetViewMode(500)")
        elif opcao == '3': xbmc.executebuiltin("Container.SetViewMode(501)")
        elif opcao == '4': xbmc.executebuiltin("Container.SetViewMode(508)")
        elif opcao == '5': xbmc.executebuiltin("Container.SetViewMode(504)")
        elif opcao == '6': xbmc.executebuiltin("Container.SetViewMode(503)")
        elif opcao == '7': xbmc.executebuiltin("Container.SetViewMode(515)")

def limpa(texto):
        texto = texto.replace('ç','c').replace('ã','a').replace('õ','o')
        texto = texto.replace('â','a').replace('ê','e').replace('ô','o')
        texto = texto.replace('á','a').replace('é','e').replace('í','i').replace('ó','o').replace('ú','u')
        texto = texto.replace(' ','-')
        texto = texto.lower()

        return texto

def sinopse(urlF):
        html = openURL(urlF)
        soup = BeautifulSoup(html, 'html.parser')
        temp = []
        plot = []
        genre = []
        try:
                plot=soup.select('.sinopse > span:nth-child(2)')[0].text
                year=soup.select('.post-description > p:nth-child(4) > span:nth-child(2)')[0].text
                genre=soup.select('.post-description > p:nth-child(6) > span:nth-child(2)')[0].text
                name_ori=soup.select('.post-description > p:nth-child(3) > span:nth-child(2)')[0].text
                if ',' in genre :
                        genre = genre.split(',')
                else:
                        genre = [genre]
                if '-' in year : year = year.split('-')[0]
                temp = ({'plot':plot,'year':int(year),'genre':genre,'titleoriginal':name_ori})
                plot = dict(temp)
        except:
                plot = ({'plot':'','year':0,'genre':["A","B","C"],'titleoriginal':''})
                pass

        try:
                plot['episodes'] = extract_episodes(soup)
        except Exception:
                plot['episodes'] = []

        return plot

def unshuffle_string(e):
        n = len(e)
        r = [None] * n
        a = [False] * n
        o = 0

        for t in range(n):
                while a[o]:
                        o = (o + 1) % n
                a[o] = True
                r[t] = e[o]
                o = (o + 3) % n

        return "".join(r)

############################################################################################################

def get_params():
        param = {}
        paramstring = sys.argv[2] if len(sys.argv) > 2 else ''
        if len(paramstring) >= 2:
                params = paramstring[1:] if paramstring.startswith('?') else paramstring
                if params.endswith('/'):
                        params = params[:-1]
                for pair in params.split('&'):
                        if '=' not in pair:
                                continue
                        key, value = pair.split('=', 1)
                        param[key] = value

        return param

params    = get_params()
url       = None
name      = None
mode      = None
iconimage = None
serie     = None
epkey     = None

try    : url=urllib.parse.unquote_plus(params["url"])
except : pass
try    : name=urllib.parse.unquote_plus(params["name"])
except : pass
try    : mode=int(params["mode"])
except : pass
try    : iconimage=urllib.parse.unquote_plus(params["iconimage"])
except : pass
try    : serie=urllib.parse.unquote_plus(params["serie"])
except : pass
try    : epkey=urllib.parse.unquote_plus(params["epkey"])
except : pass

print("Mode: "+str(mode))
print("URL: "+str(url))
print("Name: "+str(name))
print("Iconimage: "+str(iconimage))

###############################################################################################################

if   mode is None : menuPrincipal()
elif mode == 10   : getCategorias(url)
elif mode == 20   : getFilmes(name,url,iconimage)
elif mode == 25   : getSeries(name,url,iconimage)
elif mode == 26   : getTemporadas(name,url,iconimage)
elif mode == 27   : getEpisodios(name,url,iconimage)
elif mode == 30   : doPesquisaSeries()
elif mode == 35   : doPesquisaFilmes()
elif mode == 98   : getInfo(url)
elif mode == 99   : playTrailer(name,url,iconimage)
elif mode == 100  : player(name,url,iconimage)
elif mode == 110  : player_series(name,url,iconimage,serie,epkey)
elif mode == 120  : toggle_movie_watched(url,name)
elif mode == 121  : toggle_episode_watched(serie,epkey,name)
elif mode == 122  : toggle_series_watched(url,name)
elif mode == 999  : openConfig()

xbmcplugin.endOfDirectory(int(sys.argv[1]))
