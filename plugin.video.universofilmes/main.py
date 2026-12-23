#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
UniversoFilmes - plugin.video.universofilmes

Addon de video para o Kodi que navega no catalogo do site
https://universofilmes.com (Universo Filmes) e reproduz os filmes/series
a partir dos links magnet publicados nas paginas de detalhe, usando o
plugin.video.elementum como engine de streaming torrent.

O botao "Download" do site passa por um intersticial de anuncios, porem a
API REST publica do WordPress (/wp-json/wp/v2/posts?slug=...) expoe o
conteudo completo do post, incluindo os links magnet. Esse e o caminho
usado por este addon (com fallback para o HTML da pagina).
"""

import hashlib
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import urllib.error
from pathlib import Path

try:
    import xbmc
    import xbmcaddon
    import xbmcgui
    import xbmcplugin
except ImportError:  # ambiente de teste sem Kodi: stubs sao injetados pelo harness
    xbmc = xbmcaddon = xbmcgui = xbmcplugin = None  # type: ignore

ADDON_ID = "plugin.video.universofilmes"
ADDON_NAME = "UniversoFilmes"
TAG = "[plugin.video.universofilmes]"

BASE_URL = "https://universofilmes.com"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
PER_PAGE = 14  # itens por pagina no site

ELEMENTUM_ID = "plugin.video.elementum"
YOUTUBE_ID = "plugin.video.youtube"

GENRES = [
    ("acao", "Ação"),
    ("aventura", "Aventura"),
    ("comedia", "Comédia"),
    ("crime", "Crime"),
    ("drama", "Drama"),
    ("ficcao", "Ficção"),
    ("ficcao-cientifica", "Ficção científica"),
    ("terror", "Terror"),
    ("romance", "Romance"),
    ("familia", "Família"),
    ("animacao", "Animação"),
    ("suspense", "Suspense"),
    ("fantasia", "Fantasia"),
    ("documentario", "Documentário"),
    ("misterio", "Mistério"),
    ("guerra", "Guerra"),
    ("historia", "História"),
    ("musical", "Musical"),
    ("faroeste", "Faroeste"),
]

YEARS = [
    2026, 2025, 2024, 2023, 2022, 2021, 2020, 2019, 2018, 2017, 2016,
    2015, 2014, 2013, 2012, 2011, 2010, 2009, 2008, 2007, 2006, 2005,
    2004, 2003, 2002, 2001, 2000, 1999, 1998, 1997, 1996, 1995, 1994,
    1993, 1992, 1991, 1990, 1989, 1988, 1987, 1986, 1985, 1984, 1983,
    1982, 1981, 1980, 1979, 1978, 1977, 1976, 1974, 1973, 1971, 1967,
    1959, 1956, 1941,
]

# ---------------------------------------------------------------------------
# Utilidades de rede / parsing
# ---------------------------------------------------------------------------

def log(msg):
    try:
        xbmc.log("%s %s" % (TAG, msg), xbmc.LOGINFO)
    except Exception:
        pass


def notify(title, message, time_ms=4000):
    try:
        xbmcgui.Dialog().notification(title, message, xbmcgui.NOTIFICATION_INFO, time_ms)
    except Exception:
        pass


def fetch(url, timeout=20):
    """GET simples com UA de navegador. Retorna texto (str) ou '' em erro."""
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/json,*/*",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
        return data.decode("utf-8", errors="replace")
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
        log("fetch falhou: %s -> %s" % (url, exc))
        return ""


def clean_text(s):
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def tmdb_resize(url, size):
    """Troca o tamanho da imagem TMDB (w300 -> w500/w1280 etc.)."""
    if not url:
        return url
    return re.sub(r"/t/p/w\d+/", "/t/p/%s/" % size, url)


def slug_from_url(url):
    path = urllib.parse.urlparse(url).path.rstrip("/")
    return path.rsplit("/", 1)[-1]


def is_elementum_installed():
    try:
        xbmcaddon.Addon(ELEMENTUM_ID)
        return True
    except Exception:
        return False


def plugin_url(handle, params):
    qs = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    return "plugin://%s/?%s" % (ADDON_ID, qs)


# ---------------------------------------------------------------------------
# Estado "assistido" (persistido em addon_data, com fallback local)
# ---------------------------------------------------------------------------

def _watched_candidates():
    paths = []
    try:
        profile = xbmcaddon.Addon(ADDON_ID).getAddonInfo("profile")
        if profile:
            profile = xbmc.translatePath(profile)
            paths.append(os.path.join(profile, "watched.json"))
    except Exception:
        pass
    try:
        xdg = os.environ.get("XDG_DATA_HOME") or os.path.join(
            os.path.expanduser("~"), ".local", "share"
        )
        paths.append(os.path.join(xdg, "kodi", "userdata", "addon_data", ADDON_ID, "watched.json"))
    except Exception:
        pass
    legacy = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watched.json")
    paths.append(legacy)
    out = []
    seen = set()
    for p in paths:
        n = os.path.normpath(p)
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def watched_path():
    return _watched_candidates()[0]


def _normalize_watched_key(key):
    if not key:
        return ""
    key = str(key).strip()
    if key.startswith("magnet:"):
        return key
    # normaliza URLs do site (http/https, barra final, query/fragment)
    if key.startswith("http://") or key.startswith("https://"):
        try:
            p = urllib.parse.urlsplit(key)
            scheme = "https" if p.scheme in ("http", "https") else p.scheme
            netloc = (p.netloc or "").lower()
            path = (p.path or "/").rstrip("/") or "/"
            query = "&".join(sorted(filter(None, (p.query or "").split("&"))))
            return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))
        except Exception:
            return key.rstrip("/")
    return key


def _load_watched_dict():
    merged = {}
    for path in _watched_candidates():
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            continue
        watched = data.get("watched", {}) if isinstance(data, dict) else {}
        if isinstance(watched, dict):
            merged.update(watched)
        elif isinstance(watched, list):
            for k in watched:
                merged[str(k)] = True
    return merged


def _write_watched_dict(data):
    errors = []
    for path in _watched_candidates():
        try:
            Path(os.path.dirname(path)).mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"watched": data}, fh, ensure_ascii=False, indent=1)
        except Exception as exc:
            errors.append(exc)
    if errors and len(errors) == len(_watched_candidates()):
        raise errors[0]


def load_watched():
    data = _load_watched_dict()
    migrated = {}
    changed = False
    for raw_key, value in data.items():
        key = _normalize_watched_key(raw_key)
        if key != raw_key:
            changed = True
        migrated[key] = bool(value)
    if changed:
        try:
            _write_watched_dict(migrated)
        except Exception:
            pass
    return migrated


def is_watched(key):
    key = _normalize_watched_key(key)
    if not key:
        return False
    watched = load_watched()
    if key in watched:
        return bool(watched[key])
    # compat: chave antiga salva sem normalizar / url-encoded
    alt = urllib.parse.unquote(key)
    return bool(watched.get(alt))


def set_watched(key, watched):
    key = _normalize_watched_key(key)
    if not key:
        return False
    data = _load_watched_dict()
    for existing in [k for k in list(data.keys()) if _normalize_watched_key(k) == key]:
        del data[existing]
    if watched:
        data[key] = True
    _write_watched_dict(data)
    return watched


def magnet_hash(magnet):
    m = re.search(r"btih:([a-zA-Z0-9]+)", magnet or "", re.I)
    if m:
        return m.group(1).lower()
    return hashlib.sha1((magnet or "").encode("utf-8", "ignore")).hexdigest()


def source_key(entry):
    magnet = (entry or {}).get("magnet", "")
    return magnet_hash(magnet) if magnet else ""


def is_source_watched(entry):
    magnet = (entry or {}).get("magnet", "")
    h = magnet_hash(magnet)
    return is_watched(h) or is_watched(magnet)


def sync_title_watched(detail_url):
    """Marca o título como visto quando suas fontes estiverem vistas.

    Série (itens com episódio): só quando todos os episódios/fontes
    estiverem vistos. Filme: quando qualquer fonte estiver vista.
    """
    if not detail_url:
        return
    try:
        detail = get_post_detail(detail_url)
    except Exception:
        return
    magnets = detail.get("magnets", []) or []
    if not magnets:
        return
    is_series = any((m.get("episode") or "") for m in magnets)
    if is_series:
        done = all(is_source_watched(m) for m in magnets)
    else:
        done = any(is_source_watched(m) for m in magnets)
    if done != is_watched(detail_url):
        try:
            set_watched(detail_url, done)
        except Exception:
            pass


def mark_watched_action(params):
    key = params.get("key", "")
    if not key:
        return
    new_state = not is_watched(key)
    try:
        set_watched(key, new_state)
    except Exception as exc:
        log("erro ao salvar assistido: %s" % exc)
        notify(ADDON_NAME, "Não foi possível salvar o estado.")
        return
    if params.get("kind") == "source":
        sync_title_watched(params.get("url", ""))
    notify(ADDON_NAME, "Marcado como assistido" if new_state else "Removido dos assistidos")
    try:
        refresh = params.get("refresh", "")
        if refresh:
            xbmc.executebuiltin("Container.Update(%s,replace)" % refresh)
        else:
            xbmc.executebuiltin("Container.Refresh")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Parsing das listagens (cards)
# ---------------------------------------------------------------------------

# Layout novo (universofilmes.com): <a class="card" href="..."> ... </a>
CARD_RE = re.compile(
    r'<a[^>]*class="[^"]*\bcard\b[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
    re.S | re.I,
)
# Layout antigo (cp-card / article)
CARD_RE_LEGACY = re.compile(
    r'<article[^>]*class="cp-card[^"]*"[^>]*>(.*?)</article>', re.S | re.I
)


def _parse_card_block(url: str, block: str) -> dict:
    url = html.unescape(url)

    title = ""
    m = re.search(r"<strong>([^<]+)</strong>", block)
    if m:
        title = clean_text(m.group(1))
    if not title:
        m = re.search(r'class="cp-card-title"[^>]*>([^<]+)<', block)
        if m:
            title = clean_text(m.group(1))
    if not title:
        m = re.search(r'aria-label="([^"]+)"', block)
        if m:
            title = clean_text(m.group(1))
    if not title:
        m = re.search(r'<img[^>]*alt="([^"]+)"', block)
        if m:
            title = clean_text(m.group(1))

    poster = ""
    m = re.search(r'<img[^>]*class="[^"]*poster[^"]*"[^>]*src="([^"]+)"', block)
    if not m:
        m = re.search(r'<img[^>]*src="([^"]+)"[^>]*class="[^"]*poster[^"]*"', block)
    if not m:
        m = re.search(r'<img[^>]*src="([^"]+)"', block)
    if m:
        poster = html.unescape(m.group(1))

    quality = ""
    # novo: <small>WEB-DL</small> dentro de .art (antes do strong)
    m = re.search(r'<div class="art"[^>]*>.*?<small>([^<]+)</small>', block, re.S | re.I)
    if m:
        quality = clean_text(m.group(1))
    if not quality:
        m = re.search(r'class="cp-tag cp-quality"[^>]*title="([^"]+)"', block)
        if m:
            quality = clean_text(m.group(1))
    if not quality:
        m = re.search(r'class="cp-tag cp-quality"[^>]*>([^<]+)<', block)
        if m:
            quality = clean_text(m.group(1))

    imdb = ""
    m = re.search(r'class="[^"]*(?:cp-imdb|rating)[^"]*"[^>]*>(.*?)</span>', block, re.S | re.I)
    if m:
        imdb = clean_text(m.group(1)).replace("IMDb", "").strip()
        if imdb == "-":
            imdb = ""

    audio = ""
    m = re.search(r'class="cp-audio"[^>]*>([^<]+)<', block)
    if m:
        audio = clean_text(m.group(1))
    if not audio:
        # novo: <small title="Dual Áudio">Dual Áudio</small> dentro de .meta
        m = re.search(r'<div class="meta"[^>]*>.*?<small[^>]*title="([^"]+)"[^>]*>', block, re.S | re.I)
        if m:
            audio = clean_text(m.group(1))
        if not audio:
            m = re.search(r'<div class="meta"[^>]*>.*?<small[^>]*>([^<]+)</small>\s*</div>', block, re.S | re.I)
            if m:
                audio = clean_text(m.group(1))

    return {
        "title": title or slug_from_url(url),
        "url": url,
        "poster": poster,
        "quality": quality,
        "imdb": imdb,
        "audio": audio,
    }


def parse_cards(page_html: str) -> list:
    """Extrai os cards de filme/serie da pagina de listagem."""
    items = []
    seen = set()

    # Layout novo: <a class="card" href="...">...</a>
    for href, block in CARD_RE.findall(page_html):
        url = html.unescape(href)
        if "/categoria/" in url or url.rstrip("/") == BASE_URL.rstrip("/"):
            continue
        if url in seen:
            continue
        seen.add(url)
        items.append(_parse_card_block(url, block))

    if items:
        return items

    # Fallback: layout antigo cp-card
    for block in CARD_RE_LEGACY.findall(page_html):
        m = re.search(r'href="([^"]+)"[^>]*class="cp-poster"', block)
        if not m:
            m = re.search(r'href="([^"]+)"', block)
        if not m:
            continue
        url = html.unescape(m.group(1))
        if url in seen:
            continue
        seen.add(url)
        items.append(_parse_card_block(url, block))

    return items


def has_next_page(page_html, items, page):
    next_page = page + 1
    if re.search(r"page/%d/" % next_page, page_html):
        return True
    # Alguns templates usam ?paged=N (busca/ano)
    if re.search(r"[?&](?:paged|page)=%d\b" % next_page, page_html):
        return True
    return len(items) >= PER_PAGE


# ---------------------------------------------------------------------------
# Pagina de detalhe: magnets + metadados (REST com fallback HTML)
# ---------------------------------------------------------------------------

MAGNET_RE = re.compile(r"magnet:\?[^\"'<>\s]+")

EPISODE_MARKER_RE = re.compile(r"EPIS[ÓO]DIO\s*0*(\d+)", re.I)
EPISODE_RANGE_MARKER_RE = re.compile(
    r"EPIS[ÓO]DIOS?\s*0*(\d+)\s*(?:AO|A|À|-)\s*0*(\d+)", re.I)
SEASON_CODE_RE = re.compile(r"[Ss](\d{1,2})[Ee](\d{1,2})\b")
SEASON_RANGE_RE = re.compile(r"[Ss](\d{1,2})[Ee](\d{1,2})((?:-E?\d{1,2})+)(?!\d)")
SEASON_ONLY_RE = re.compile(r"[Ss](\d{1,2})(?![Ee\d])")


def season_hint_from_slug(slug):
    m = re.search(r"(\d+)a-temporada", slug or "")
    if m:
        return int(m.group(1))
    m = re.search(r"-s(\d{1,2})-", slug or "")
    if m:
        return int(m.group(1))
    return 0


def extract_magnets(content_html, season_hint=0):
    """
    Retorna lista de dicts {version, episode, magnet} na ordem de aparicao.

    episode: codigo tipo "S02E03" (temporada/episodio), detectado do dn= do
    magnet ou do marcador "EPISODIO NN" que antecede o link no post.
    Posts de serie sem codigo por episodio (pack) viram "Pack S02".
    """
    content_html = html.unescape(content_html or "")
    results = []
    seen = set()
    for m in MAGNET_RE.finditer(content_html):
        magnet = m.group(0).strip().rstrip('",)')
        if magnet in seen:
            continue
        seen.add(magnet)

        before = content_html[max(0, m.start() - 800):m.start()]

        # --- codigo do episodio (prioridade: dn= do magnet) ---
        dn = ""
        dm = re.search(r"[?&]dn=([^&]+)", magnet)
        if dm:
            dn = urllib.parse.unquote(dm.group(1))

        episode = ""
        rm = SEASON_RANGE_RE.search(dn)
        if rm:
            # intervalo/lista no dn= (ex.: S05E01-02-03-04-05 ou S05E06-10)
            season = int(rm.group(1))
            first = int(rm.group(2))
            tail_nums = [int(x) for x in re.findall(r"E?(\d{1,2})", rm.group(3))]
            last = tail_nums[-1] if tail_nums else first
            if last > first:
                episode = "S%02dE%02d-E%02d" % (season, first, last)
            else:
                episode = "S%02dE%02d" % (season, first)
        if not episode:
            em = SEASON_CODE_RE.search(dn)
            if em:
                episode = "S%02dE%02d" % (int(em.group(1)), int(em.group(2)))
        if not episode:
            sm = SEASON_ONLY_RE.search(dn) or SEASON_CODE_RE.search(dn)
            season = int(sm.group(1)) if sm else (season_hint or 1)
            # marcador textual de intervalo ("EPISODIO 01 ao 05:" / "01 e 02")
            ranges = EPISODE_RANGE_MARKER_RE.findall(before)
            # formato tabela novo: "Episódio 01 e 02" (sem "ao/a")
            if not ranges:
                ranges = re.findall(
                    r"EPIS[ÓO]DIOS?\s*0*(\d+)\s*(?:e|,)\s*0*(\d+)", before, re.I
                )
            if ranges:
                ep1, ep2 = int(ranges[-1][0]), int(ranges[-1][1])
                if ep2 > ep1:
                    episode = "S%02dE%02d-E%02d" % (season, ep1, ep2)
                else:
                    episode = "S%02dE%02d" % (season, ep1)
            else:
                # marcador textual de episodio unico ("EPISODIO 03:")
                markers = EPISODE_MARKER_RE.findall(before)
                if markers:
                    ep_num = int(markers[-1])
                    episode = "S%02dE%02d" % (season, ep_num)
                elif dn and re.search(r"complete|pack|temporada|cole", dn, re.I):
                    episode = ("Pack S%02d" % season) if (sm or season_hint) else "Pack"

        # --- versao (audio) declarada no post ---
        version = ""
        # formato antigo: "Versao X"
        vm = None
        for cand in re.finditer(r"Vers[aã]o\s*:?\s*([^<]{1,60})", before, re.I):
            vm = cand
        if vm:
            version = clean_text(vm.group(1))
        # formato novo (tabela): <td class="version">Dual Áudio</td>
        if not version:
            vm2 = None
            for cand in re.finditer(r'class="version"[^>]*>([^<]{1,60})<', before, re.I):
                vm2 = cand
            if vm2:
                version = clean_text(vm2.group(1))
        if not version and dn:
            if episode:
                # episodio ja identificado: usar so a dica de audio do dn,
                # para nao repetir "S02E02 ... WEB-DL" no titulo
                if re.search(r"\bDUAL\b", dn, re.I):
                    version = "Dual Áudio"
                elif re.search(r"NACIONAL", dn, re.I):
                    version = "Nacional"
                elif re.search(r"DUB", dn, re.I):
                    version = "Dublado"
                elif re.search(r"LEG", dn, re.I):
                    version = "Legendado"
            else:
                version = dn

        results.append({"version": version, "episode": episode, "magnet": magnet})
    return results


INFO_LABELS = [
    "Título no Brasil", "Titulo no Brasil",
    "Título Original", "Titulo Original",
    "Diretor", "Gênero", "Genero", "Ano de lançamento", "Ano de lancamento",
    "Nota no IMDb", "Qualidade", "Formato", "Tamanho", "Duração", "Duracao",
    "Idioma", "Legenda",
]


def parse_info_table(content_html):
    info = {}
    # Formato REST/antigo: <strong>Label:</strong> valor
    for label in INFO_LABELS:
        m = re.search(
            r"<strong>\s*%s\s*:</strong>\s*([^<]{1,200})" % re.escape(label),
            content_html, re.I,
        )
        if m:
            info[label] = clean_text(m.group(1))

    # Formato novo (universofilmes.com): <p><b>Título original</b> ...</p>
    # e <div class="tags"><small>2026</small>...<span class="rating"><b>IMDb</b> 5.7</span><small>97min</small></div>
    if not get_info_label(info, "Título Original", "Titulo Original"):
        m = re.search(r"<b>\s*T[íi]tulo original\s*</b>\s*([^<]{1,200})", content_html, re.I)
        if m:
            info["Título Original"] = clean_text(m.group(1))
    if not get_info_label(info, "Diretor"):
        m = re.search(r"<b>\s*Diretor\s*</b>\s*([^<]{1,200})", content_html, re.I)
        if m:
            info["Diretor"] = clean_text(m.group(1))
    if not get_info_label(info, "Ano de lançamento", "Ano de lancamento"):
        m = re.search(r'<div class="tags"[^>]*>\s*<small>(\d{4})</small>', content_html, re.I)
        if m:
            info["Ano de lançamento"] = m.group(1)
    if not get_info_label(info, "Nota no IMDb"):
        m = re.search(r'class="rating"[^>]*>.*?<b>\s*IMDb\s*</b>\s*([^<]{1,20})', content_html, re.S | re.I)
        if m:
            val = clean_text(m.group(1))
            if val and val != "-":
                info["Nota no IMDb"] = val
    if not get_info_label(info, "Duração", "Duracao"):
        m = re.search(r'<div class="tags"[^>]*>.*?<small>(\d+\s*min)</small>', content_html, re.S | re.I)
        if m:
            info["Duração"] = clean_text(m.group(1))
    if not get_info_label(info, "Qualidade"):
        m = re.search(r'<div class="tags"[^>]*>\s*<small>\d{4}</small>\s*<small>([^<]+)</small>', content_html, re.I)
        if m:
            info["Qualidade"] = clean_text(m.group(1))

    # Specs panel novo: <div>Idioma<strong>Português / Polonês</strong></div>
    for label, keys in [
        ("Idioma", ("Idioma",)),
        ("Legenda", ("Legenda",)),
        ("Tamanho", ("Tamanho",)),
        ("Formato", ("Formato",)),
    ]:
        if not get_info_label(info, *keys):
            m = re.search(r">\s*%s\s*<strong>([^<]{1,200})</strong>" % re.escape(label), content_html, re.I)
            if m:
                info[label] = clean_text(m.group(1))

    # Gênero novo: links de categoria dentro de .categories (exclui resolução/filmes/series)
    if not get_info_label(info, "Gênero", "Genero"):
        cats = re.findall(r'class="categories"[^>]*>(.*?)</p>', content_html, re.S | re.I)
        if cats:
            names = [clean_text(x) for x in re.findall(r'rel="category tag"[^>]*>([^<]+)<', cats[0], re.I)]
            skip = {"filmes", "séries", "series", "1080p", "720p", "4k", "destaques", "lancamentos", "lançamentos"}
            names = [n for n in names if n.lower() not in skip]
            if names:
                info["Gênero"] = ", ".join(names)

    return info


def parse_synopsis(content_html):
    # Formato novo: <div class="synopsis"> ... <h2>Sinopse</h2> texto ... </div>
    m = re.search(r'class="synopsis"[^>]*>(.*?)</div>', content_html, re.S | re.I)
    if m:
        block = m.group(1)
        block = re.sub(r"<h2[^>]*>.*?</h2>", " ", block, flags=re.S | re.I)
        txt = clean_text(block)
        if txt:
            return txt
    # Formato REST/antigo: SINOPSE:</strong> ...
    m = re.search(r"SINOPSE\s*:</strong>(.*?)</p>", content_html, re.S | re.I)
    if m:
        return clean_text(m.group(1))
    m = re.search(r"SINOPSE\s*:?\s*</?[^>]*>([^<]{20,})", content_html, re.S | re.I)
    if m:
        return clean_text(m.group(1))
    return ""


def parse_trailer_id(page_html):
    m = re.search(r'data-cp-video="([^"]+)"', page_html or "")
    if m:
        return m.group(1)
    m = re.search(r"youtube\.com/(?:embed|watch\?v=)([A-Za-z0-9_-]{6,})", page_html or "")
    if m:
        return m.group(1)
    return ""


def parse_og(page_html, prop):
    m = re.search(
        r'<meta[^>]*property="%s"[^>]*content="([^"]+)"' % re.escape(prop),
        page_html or "", re.I,
    )
    if m:
        return html.unescape(m.group(1))
    m = re.search(
        r'<meta[^>]*content="([^"]+)"[^>]*property="%s"' % re.escape(prop),
        page_html or "", re.I,
    )
    if m:
        return html.unescape(m.group(1))
    return ""


def get_post_detail(url):
    """
    Retorna dict com chaves: magnets, info, synopsis, poster, fanart, trailer.
    Usa a API REST do WordPress; cai para o HTML se necessario.
    """
    slug = slug_from_url(url)
    api_url = "%s/wp-json/wp/v2/posts?slug=%s" % (BASE_URL, urllib.parse.quote(slug))
    raw = fetch(api_url)
    content = ""
    if raw:
        try:
            data = json.loads(raw)
            if data:
                content = data[0].get("content", {}).get("rendered", "") or ""
        except (ValueError, TypeError, IndexError):
            content = ""

    page_html = ""
    if not content:
        page_html = fetch(url)
        content = page_html

    magnets = extract_magnets(content, season_hint_from_slug(slug))

    info = parse_info_table(content)
    synopsis = parse_synopsis(content)

    # poster vindo do conteudo (imagem TMDB) ou og:image
    poster = ""
    m = re.search(r'<img[^>]*src="(https://image\.tmdb\.org/[^"]+)"', content)
    if m:
        poster = m.group(1)

    if not page_html:
        page_html = fetch(url)

    # fallback: alguns dados/metadados só aparecem no HTML (layout novo)
    if page_html:
        if not magnets:
            magnets = extract_magnets(page_html, season_hint_from_slug(slug))
        if not synopsis:
            synopsis = parse_synopsis(page_html)
        html_info = parse_info_table(page_html)
        for k, v in html_info.items():
            if v and not info.get(k):
                info[k] = v
        if not poster:
            m = re.search(r'<img[^>]*class="[^"]*poster[^"]*"[^>]*src="(https://image\.tmdb\.org/[^"]+)"', page_html)
            if not m:
                m = re.search(r'<img[^>]*src="(https://image\.tmdb\.org/[^"]+)"[^>]*class="[^"]*poster[^"]*"', page_html)
            if m:
                poster = m.group(1)

    og_image = parse_og(page_html, "og:image")
    if not poster:
        poster = og_image
    fanart = tmdb_resize(og_image or poster, "w1280") if (og_image or poster) else ""
    trailer = parse_trailer_id(page_html or content)

    return {
        "magnets": magnets,
        "info": info,
        "synopsis": synopsis,
        "poster": tmdb_resize(poster, "w500") if poster else "",
        "fanart": fanart,
        "trailer": trailer,
        "page_html": page_html,
    }


def get_info_label(info, *names):
    for n in names:
        if info.get(n):
            return info[n]
    return ""


def minutes_to_seconds(text):
    m = re.search(r"(\d+)", text or "")
    if not m:
        return 0
    return int(m.group(1)) * 60


def parse_rating(text):
    try:
        return float(str(text).replace(",", ".").strip())
    except (ValueError, TypeError):
        return 0.0


# ---------------------------------------------------------------------------
# Construcao de itens Kodi
# ---------------------------------------------------------------------------

def make_list_item(label, url="", thumb="", poster="", fanart="", info=None,
                   art_icon="", is_folder=False, watched=False, context_items=None):
    li = xbmcgui.ListItem(label=label, path=url)
    art = {}
    if thumb:
        art["thumb"] = thumb
    if poster:
        art["poster"] = poster
        if not art.get("thumb"):
            art["thumb"] = poster
    if fanart:
        art["fanart"] = fanart
    if art_icon:
        art["icon"] = art_icon
    if art:
        li.setArt(art)
    info = dict(info or {})
    if watched:
        info["playcount"] = 1
        if not label.startswith("[Visto] "):
            label = "[Visto] " + label
            li.setLabel(label)
    if info:
        try:
            li.setInfo("video", info)
        except Exception:
            pass
    if context_items:
        try:
            li.addContextMenuItems(context_items)
        except Exception:
            pass
    li.setIsFolder(is_folder)
    if not is_folder:
        # Sem isto o Kodi nao reconhece o item como reproduzivel: o clique
        # abre o menu de contexto em vez de tocar (so "Reproduzir" funcionava).
        li.setProperty("IsPlayable", "true")
    return li


def add_item(handle, label, url, is_folder, thumb="", poster="", fanart="", info=None,
             content_type="", watched=False, context_items=None):
    li = make_list_item(label, url=url, thumb=thumb, poster=poster,
                        fanart=fanart, info=info, is_folder=is_folder,
                        watched=watched, context_items=context_items)
    xbmcplugin.addDirectoryItem(handle, url, li, isFolder=is_folder)
    return li


# ---------------------------------------------------------------------------
# URLs do site por tipo de listagem
# ---------------------------------------------------------------------------

def listing_url(kind, key, page):
    if kind == "category":
        if page > 1:
            return "%s/categoria/%s/page/%d/" % (BASE_URL, key, page)
        return "%s/categoria/%s/" % (BASE_URL, key)
    if kind == "year":
        if page > 1:
            return "%s/?s=&cp_year=%s&paged=%d" % (BASE_URL, key, page)
        return "%s/?s=&cp_year=%s" % (BASE_URL, key)
    if kind == "search":
        q = urllib.parse.quote_plus(key)
        if page > 1:
            return "%s/?s=%s&paged=%d" % (BASE_URL, q, page)
        return "%s/?s=%s" % (BASE_URL, q)
    return BASE_URL + "/"


# ---------------------------------------------------------------------------
# Telas
# ---------------------------------------------------------------------------

def show_root(handle):
    entries = [
        ("Filmes", "list", {"kind": "category", "key": "filmes", "page": 1, "label": "Filmes"}),
        ("Séries", "list", {"kind": "category", "key": "series", "page": 1, "label": "Séries"}),
        ("Destaques", "list", {"kind": "category", "key": "destaques", "page": 1, "label": "Destaques"}),
        ("Lançamentos 2026", "list", {"kind": "year", "key": "2026", "page": 1, "label": "Lançamentos 2026"}),
        ("Gêneros", "genres", {}),
        ("Anos", "years", {}),
        ("Buscar", "search_prompt", {}),
    ]
    for label, mode, params in entries:
        p = {"mode": mode}
        p.update(params)
        url = plugin_url(handle, p)
        add_item(handle, label, url, True)
    xbmcplugin.endOfDirectory(handle)


def show_genres(handle):
    for slug, name in GENRES:
        url = plugin_url(handle, {"mode": "list", "kind": "category",
                                  "key": slug, "page": 1, "label": name})
        add_item(handle, name, url, True)
    xbmcplugin.endOfDirectory(handle)


def show_years(handle):
    for year in YEARS:
        url = plugin_url(handle, {"mode": "list", "kind": "year",
                                  "key": str(year), "page": 1,
                                  "label": "Filmes de %d" % year})
        add_item(handle, str(year), url, True)
    xbmcplugin.endOfDirectory(handle)


def show_listing(handle, kind, key, page, label=""):
    url = listing_url(kind, key, page)
    page_html = fetch(url)
    if not page_html:
        notify(ADDON_NAME, "Não foi possível carregar a lista.")
        xbmcplugin.endOfDirectory(handle)
        return

    items = parse_cards(page_html)
    if not items:
        notify(ADDON_NAME, "Nenhum título encontrado.")
        xbmcplugin.endOfDirectory(handle)
        return

    is_series_page = (kind == "category" and key == "series")
    content_type = "tvshows" if is_series_page else "movies"
    try:
        xbmcplugin.setContent(handle, content_type)
    except Exception:
        pass

    for it in items:
        poster_big = tmdb_resize(it["poster"], "w500") if it["poster"] else ""
        title = it["title"]
        info = {"title": title, "label": title}
        year_m = re.search(r"-(\d{4})-?", slug_from_url(it["url"]))
        if year_m:
            info["year"] = int(year_m.group(1))
        rating = parse_rating(it["imdb"])
        if rating:
            info["rating"] = rating
        if it["audio"]:
            info["label2"] = it["audio"]
        parts = [p for p in (it["quality"], it["audio"]) if p]
        label_text = title
        if parts:
            label_text = "%s  [%s]" % (title, " • ".join(parts))

        item_url = plugin_url(handle, {"mode": "detail", "url": it["url"]})
        watched = is_watched(it["url"])
        ctx = [(
            "Desmarcar como assistido" if watched else "Marcar como assistido",
            "RunPlugin(%s)" % plugin_url(handle, {
                "mode": "mark_watched", "key": it["url"], "url": it["url"], "kind": "title",
            }),
        )]
        add_item(handle, label_text, item_url, True,
                 thumb=it["poster"], poster=poster_big, info=info,
                 watched=watched, context_items=ctx)

    if has_next_page(page_html, items, page):
        nxt = {"mode": "list", "kind": kind, "key": key,
               "page": page + 1, "label": label}
        add_item(handle, "Próxima página »", plugin_url(handle, nxt), True)

    xbmcplugin.endOfDirectory(handle)


def show_search_prompt(handle):
    query = ""
    try:
        query = (xbmcgui.Dialog().input("Buscar no Universo Filmes") or "").strip()
    except Exception:
        try:
            kb = xbmc.Keyboard("", "Buscar no Universo Filmes")
            kb.doModal()
            if kb.isConfirmed():
                query = (kb.getText() or "").strip()
        except Exception:
            query = ""
    if query:
        # lista direto nesta invocacao: retornar sem endOfDirectory (ex.:
        # apos executebuiltin Container.Update) faz o Kodi registrar
        # "Error getting plugin://...mode=search_prompt" e nao listar nada
        show_listing(handle, "search", query, 1, "Buscar: " + query)
        return
    xbmcplugin.endOfDirectory(handle)


def show_detail(handle, url):
    detail = get_post_detail(url)
    info_dict = detail["info"]
    magnets = detail["magnets"]

    if not magnets:
        notify(ADDON_NAME, "Nenhum link magnet encontrado para este título.")
        xbmcplugin.endOfDirectory(handle)
        return

    title_br = get_info_label(info_dict, "Título no Brasil", "Titulo no Brasil")
    title_orig = get_info_label(info_dict, "Título Original", "Titulo Original")
    title = title_br or title_orig or slug_from_url(url).replace("-", " ").title()
    year_txt = get_info_label(info_dict, "Ano de lançamento", "Ano de lancamento")
    genre_txt = get_info_label(info_dict, "Gênero", "Genero")
    quality_txt = get_info_label(info_dict, "Qualidade")
    size_txt = get_info_label(info_dict, "Tamanho")
    duration_txt = get_info_label(info_dict, "Duração", "Duracao")
    imdb_txt = get_info_label(info_dict, "Nota no IMDb")
    director_txt = get_info_label(info_dict, "Diretor")
    plot = detail["synopsis"] or ""

    info = {
        "title": title,
        "label": title,
        "plot": plot,
    }
    if title_orig:
        info["originaltitle"] = title_orig
    if year_txt:
        try:
            info["year"] = int(re.search(r"(\d{4})", year_txt).group(1))
        except Exception:
            pass
    if genre_txt:
        info["genre"] = genre_txt
    rating = parse_rating(imdb_txt)
    if rating:
        info["rating"] = rating
    if director_txt:
        info["director"] = director_txt
    dur = minutes_to_seconds(duration_txt)
    if dur:
        info["duration"] = dur

    poster = detail["poster"]
    fanart = detail["fanart"]

    # series: o campo Tamanho costuma vir como "- GB" (sem numero) -> omitir
    clean_size = size_txt if re.search(r"\d", size_txt or "") else ""

    seen_labels = {}
    for entry in magnets:
        episode = entry.get("episode", "")
        version = entry.get("version", "") or "Magnet"
        parts = []
        if episode:
            parts.append(episode)
        if version and version != episode:
            parts.append(version)
        if quality_txt:
            parts.append(quality_txt)
        if clean_size:
            parts.append(clean_size)
        label = "Assistir • " + " • ".join(parts)
        # evita titulos identicos quando ha varios links iguais
        if label in seen_labels:
            seen_labels[label] += 1
            label = "%s (%d)" % (label, seen_labels[label])
        else:
            seen_labels[label] = 1
        src_key = source_key(entry)
        watched = is_source_watched(entry)
        play_params = {
            "mode": "play",
            "magnet": entry["magnet"],
            "label": label,
            "key": src_key,
            "url": url,
        }
        item_url = plugin_url(handle, play_params)
        ctx = [(
            "Desmarcar como assistido" if watched else "Marcar como assistido",
            "RunPlugin(%s)" % plugin_url(handle, {
                "mode": "mark_watched",
                "key": src_key,
                "url": url,
                "kind": "source",
            }),
        )]
        info_item = dict(info)
        if episode:
            # ajuda skins/Kodi a tratar como episodio quando houver codigo SxxExx
            m_se = re.search(r"S(\d{1,2})E(\d{1,2})", episode, re.I)
            if m_se:
                info_item["mediatype"] = "episode"
                info_item["season"] = int(m_se.group(1))
                info_item["episode"] = int(m_se.group(2))
                info_item["tvshowtitle"] = title
        li = make_list_item(label, url=item_url, thumb=poster, poster=poster,
                            fanart=fanart, info=info_item, is_folder=False,
                            watched=watched, context_items=ctx)
        xbmcplugin.addDirectoryItem(handle, item_url, li, isFolder=False)

    trailer_id = detail.get("trailer", "")
    if trailer_id:
        try:
            xbmcaddon.Addon(YOUTUBE_ID)
            yt_url = "plugin://%s/play/?video_id=%s" % (YOUTUBE_ID, trailer_id)
            li = make_list_item("Trailer (YouTube)", url=yt_url,
                                thumb=poster, poster=poster, fanart=fanart,
                                info=info, is_folder=False)
            xbmcplugin.addDirectoryItem(handle, yt_url, li, isFolder=False)
        except Exception:
            pass

    xbmcplugin.endOfDirectory(handle)


def _sleep_abort(monitor, seconds):
    try:
        if monitor is not None:
            return bool(monitor.waitForAbort(seconds))
        xbmc.sleep(int(seconds * 1000))
    except Exception:
        pass
    return False


def _wait_and_mark_watched(magnet, params):
    """Acompanha a reprodução e marca como assistido ao terminar (>=90%)."""
    if xbmc is None:
        return
    try:
        player = xbmc.Player()
    except Exception:
        return
    try:
        monitor = xbmc.Monitor()
    except Exception:
        monitor = None

    def _is_playing():
        try:
            return bool(player.isPlaying())
        except Exception:
            return False

    started = False
    waited = 0
    while waited < 300:
        if _is_playing():
            started = True
            break
        if _sleep_abort(monitor, 1):
            return
        waited += 1
    if not started:
        return

    last_ratio = 0.0
    elapsed = 0
    while _is_playing():
        try:
            total = player.getTotalTime()
            if total:
                last_ratio = player.getTime() / float(total)
        except Exception:
            pass
        if _sleep_abort(monitor, 1):
            return
        elapsed += 1

    if last_ratio < 0.9 and not (last_ratio == 0 and elapsed >= 300):
        return

    key = params.get("key", "") or magnet_hash(magnet)
    already = is_watched(key)
    try:
        set_watched(key, True)
    except Exception:
        return
    sync_title_watched(params.get("url", ""))
    if not already:
        notify(ADDON_NAME, "Marcado como assistido")
    try:
        refresh = params.get("refresh", "")
        if refresh:
            xbmc.executebuiltin("Container.Update(%s,replace)" % refresh)
        else:
            xbmc.executebuiltin("Container.Refresh")
    except Exception:
        pass


def play_magnet(handle, magnet, label="", params=None):
    params = params or {}
    if not is_elementum_installed():
        notify(ADDON_NAME, "Instale o plugin.video.elementum para assistir.")
        xbmcplugin.endOfDirectory(handle)
        return

    magnet = html.unescape((magnet or "").strip())
    if not magnet.startswith("magnet:"):
        notify(ADDON_NAME, "Link magnet inválido.")
        xbmcplugin.endOfDirectory(handle)
        return

    elementum_url = "plugin://%s/play?uri=%s" % (
        ELEMENTUM_ID, urllib.parse.quote(magnet, safe=""))

    li = xbmcgui.ListItem(label=label or "Assistir", path=elementum_url)
    li.setIsFolder(False)
    li.setProperty("IsPlayable", "true")
    xbmcplugin.setResolvedUrl(handle, True, li)
    _wait_and_mark_watched(magnet, params)


# ---------------------------------------------------------------------------
# Entrypoint / roteador
# ---------------------------------------------------------------------------

def main():
    if xbmc is None:
        raise RuntimeError("xbmc não disponível (fora do Kodi?)")
    argv = sys.argv
    handle = int(argv[1]) if len(argv) > 1 else 0
    params = urllib.parse.parse_qs(argv[2].lstrip("?")) if len(argv) > 2 else {}
    params = {k: v[0] for k, v in params.items()}
    mode = params.get("mode", "")

    log("main mode=%s params=%s" % (mode, params))

    if mode == "list":
        try:
            page = int(params.get("page", "1"))
        except ValueError:
            page = 1
        show_listing(handle, params.get("kind", "category"),
                     params.get("key", "filmes"), page,
                     params.get("label", ""))
    elif mode == "genres":
        show_genres(handle)
    elif mode == "years":
        show_years(handle)
    elif mode == "search_prompt":
        show_search_prompt(handle)
    elif mode == "detail":
        show_detail(handle, params.get("url", BASE_URL + "/"))
    elif mode == "mark_watched":
        mark_watched_action(params)
    elif mode == "play":
        play_magnet(handle, params.get("magnet", ""), params.get("label", ""), params)
    else:
        show_root(handle)


if __name__ == "__main__":
    main()
