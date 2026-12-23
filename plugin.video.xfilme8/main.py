# -*- coding: utf-8 -*-
"""
XFilmes para Kodi (plugin.video.xfilme8)

Addon de vídeo não oficial que navega no catálogo público de
https://www.xfilme8.com/ e reproduz os torrents do site por meio do
Elementum (plugin.video.elementum).

Como os links funcionam no site
--------------------------------
As páginas de detalhe expõem os links de torrent dentro de seções de
download por tipo de áudio (``xbr-model-download-card``, ex.:
"DUAL ÁUDIO", "DUBLADO OFICIAL", "NACIONAL"), em dois formatos:

- **magnet direto**: ``<a href="magnet:?xt=urn:btih:...">``;
- **magnet codificado** (``?go=``): o botão aponta para
  ``https://www.xfilme8.com/?go=p2.<TOKEN>``. O token muda a cada
  carregamento da página, então ele não pode ser decodificado
  localmente nem usado como chave estável. Seguindo a cadeia HTTP
  com sessão (cookies + referer): ``?go=`` redireciona (302) para
  ``receitas.php?prot=<hex>``, que redireciona via JS para
  ``formadeganhardinheiro.net/subsnew.php?prot=<mesmo hex>`` — e essa
  página contém o link ``magnet:`` completo. É isso que
  ``resolve_go_url()`` faz; os magnets são resolvidos já na abertura
  do detalhe para que o hash do torrent (chave dos "assistidos") seja
  estável. Desde o fim de 2026 o site passou a servir ``?go=`` em
  praticamente todas as páginas, incluindo as que antes eram magnet
  direto.

O rótulo de cada fonte é montado a partir do contexto na seção:

- filmes: o ``<p>`` imediatamente anterior ao botão, ex.
  ``WEB-DL 1080P [2.98 GB]`` (inclui a versão sem compactação, 4K etc.);
- séries: o texto ``EPISÓDIO 01 ao 02:`` que precede cada botão,
  complementado pela qualidade extraída do ``dn`` do magnet;
- temporadas completas: detectadas pelo ``dn`` (``S01`` sem episódio).

Reprodução via Elementum
------------------------
O magnet é entregue ao Elementum no formato público usado por outros
addons::

    plugin://plugin.video.elementum/play?uri=<magnet url-encodado>

Os itens de vídeo são itens "playable" do Kodi (``IsPlayable=true``,
``isFolder=False``) que chamam a action ``play`` deste addon; ela entrega
a URL acima via ``setResolvedUrl`` e acompanha o Player até o fim da
reprodução, marcando o filme/episódio como assistido automaticamente
(ao atingir 90% ou mais do vídeo). A marcação manual pelo menu de
contexto continua disponível.

Informações (TMDB)
------------------
Todos os itens carregam tag de vídeo completa (``mediatype``,
``imdbnumber``, ``tvshowtitle``, ``season``/``episode``, sinopse,
gêneros, duração, trailer, arte) — ver ``video_info()``,
``listing_item_info()`` e ``detail_item_info()``. Assim a opção
"Informações" do menu de contexto do Kodi abre o diálogo de
informações preenchido e com o Atualizar/Refresh executado pelo
scraper associado ao conteúdo (metadata.themoviedb.org.python para
filmes; metadata.tvshows.themoviedb.org.python para séries). O item
de contexto "Informações (TMDB)" (action ``tmdb_info``) abre o mesmo
diálogo via ``Dialog().info()`` com os dados completos da página de
detalhe daquela fonte específica.

Estrutura do site (URLs)
------------------------
- Lançamentos: ``/`` e ``/page/N/``
- Categorias: ``/categoria/<slug>/`` e ``/categoria/<slug>/page/N/``
  (filmes, series-hd, gêneros, 720p/1080p/4k, top-filmes-hd, 2026...)
- Busca: ``/buscar/?s=<termo>`` (página única, sem paginação)
- Detalhe: ``/<slug-do-titulo>/``
"""

import gzip
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html import unescape

try:
    import xbmc
    import xbmcaddon
    import xbmcgui
    import xbmcplugin
except ImportError:  # testes fora do Kodi: as funções de parsing continuam usáveis
    xbmc = xbmcaddon = xbmcgui = xbmcplugin = None

ADDON_ID = "plugin.video.xfilme8"
ELEMENTUM_ID = "plugin.video.elementum"
DEFAULT_BASE_URL = "https://www.xfilme8.com"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# Categorias do próprio site (slug da URL -> rótulo exibido).
GENRES = [
    ("Ação", "acao"),
    ("Animação", "animacao"),
    ("Aventura", "aventura"),
    ("Comédia", "comedia"),
    ("Crime", "crime"),
    ("Documentário", "documentario"),
    ("Drama", "drama"),
    ("Família", "familia"),
    ("Fantasia", "fantasia"),
    ("Ficção", "ficcao"),
    ("Ficção Científica", "ficcao-cientifica"),
    ("Mistério", "misterio"),
    ("Romance", "romance"),
    ("Suspense", "suspense"),
    ("Terror", "terror"),
]

QUALITIES = [
    ("720p", "720p"),
    ("1080p", "1080p"),
    ("4K", "4k"),
]

_addon_cache = None
_addon_tried = False


def _addon():
    global _addon_cache, _addon_tried
    if not _addon_tried:
        _addon_tried = True
        if xbmcaddon is not None:
            try:
                _addon_cache = xbmcaddon.Addon(ADDON_ID)
            except Exception:
                _addon_cache = None
    return _addon_cache


def get_string(string_id, fallback):
    addon = _addon()
    if addon is not None:
        try:
            text = addon.getLocalizedString(string_id)
            if text:
                return text
        except Exception:
            pass
    return fallback


def get_base_url():
    addon = _addon()
    if addon is not None:
        try:
            url = addon.getSetting("base_url")
            if url and url.startswith("http"):
                return url.rstrip("/")
        except Exception:
            pass
    return DEFAULT_BASE_URL


def addon_icon():
    addon = _addon()
    if addon is not None:
        try:
            return addon.getAddonInfo("icon")
        except Exception:
            pass
    return ""


def notify(message):
    if xbmcgui is not None:
        xbmcgui.Dialog().notification("XFilmes", message, xbmcgui.NOTIFICATION_INFO, 5000)


def log(message):
    if xbmc is not None:
        xbmc.log("[%s] %s" % (ADDON_ID, message), xbmc.LOGERROR)


# ---------------------------------------------------------------------------
# Rede
# ---------------------------------------------------------------------------

def fetch_html(url):
    """Baixa uma página e devolve o HTML como texto (somente stdlib)."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "pt-BR,pt;q=0.9",
            "Accept-Encoding": "gzip",
            "Referer": get_base_url() + "/",
        },
    )
    with urllib.request.urlopen(request, timeout=25) as response:
        data = response.read()
        if response.headers.get("Content-Encoding") == "gzip" or data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
    return data.decode("utf-8", "ignore")


# ---------------------------------------------------------------------------
# Magnets
# ---------------------------------------------------------------------------

def magnet_info(magnet):
    """Extrai dn (nome), xl (tamanho) e a lista de trackers do magnet."""
    query = urllib.parse.parse_qs(urllib.parse.urlparse(magnet).query)
    info = {"dn": query.get("dn", [""])[0], "xl": "", "trackers": query.get("tr", [])}
    if query.get("xl"):
        try:
            size = int(query["xl"][0])
            info["xl"] = "%.2f GB" % (size / 1e9) if size >= 1e9 else "%d MB" % (size // (1024 * 1024))
        except ValueError:
            pass
    return info


def magnet_hash(magnet):
    """Extrai o infohash (xt=urn:btih:...) de um magnet, em minúsculas."""
    match = re.search(r"xt=urn:btih:([A-Za-z0-9]+)", magnet or "")
    return match.group(1).lower() if match else (magnet or "")


def _full_magnets(text):
    """Magnets completos (com infohash) encontrados num texto/HTML.

    Ignora fragmentos como ``magnet:?xt=urn:btih:`` isolados em arrays
    de strings de scripts ofuscados (sem o hash logo em seguida).
    """
    found = []
    for candidate in re.findall(r"magnet:\?[^\s\"'<>]+", text or ""):
        if len(candidate) > 60 \
                and re.search(r"xt=urn:btih:[A-Za-z0-9]{32,40}(?:&|$)", candidate) \
                and candidate not in found:
            found.append(candidate)
    return found


def resolve_go_url(url, max_hops=6):
    """Resolve um link ``?go=p2.<token>`` do site até o magnet final.

    Cadeia (com cookies de sessão e referer entre os saltos):
    ``?go=`` --302--> ``receitas.php?prot=...`` --JS window.location-->
    ``subsnew.php?prot=...``, página que contém o ``magnet:`` completo.
    Segue também meta-refresh e ``location.replace`` se aparecerem.
    Retorna "" se a cadeia não levar a um magnet.
    """
    if not url:
        return ""
    if url.startswith("magnet:?"):
        return url
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    current = url
    referer = get_base_url() + "/"
    visited = set()
    for _ in range(max_hops):
        if current in visited:
            return ""
        visited.add(current)
        try:
            request = urllib.request.Request(
                current,
                headers={"User-Agent": USER_AGENT, "Referer": referer},
            )
            with opener.open(request, timeout=20) as response:
                body = response.read().decode("utf-8", "ignore")
                final_url = response.geturl()
        except Exception as exc:
            log("Falha ao resolver link ?go= (%s): %r" % (current[:80], exc))
            return ""
        text = unescape(body)
        magnets = _full_magnets(text)
        if magnets:
            return magnets[0]
        next_url = ""
        for pattern in (
                r'http-equiv="refresh" content="[^"]*url=([^"]+)"',
                r'window\.location(?:\.href)?\s*=\s*"([^"]+)"',
                r"location\.href\s*=\s*'([^']+)'",
                r'location\.replace\(\s*"([^"]+)"',
                r"location\.replace\(\s*'([^']+)'"):
            match = re.search(pattern, text, re.I)
            if match:
                next_url = match.group(1)
                break
        if not next_url:
            return ""
        next_url = urllib.parse.urljoin(final_url, next_url)
        if next_url.startswith("magnet:?"):
            magnets = _full_magnets(next_url)
            return magnets[0] if magnets else ""
        referer = final_url
        current = next_url
    return ""


def _source_key(source):
    """Chave estável de uma fonte: hash do magnet (ou do ?go= se não resolveu)."""
    return magnet_hash(source.get("magnet", "")) or magnet_hash(source.get("go_url", ""))


def elementum_play_url(magnet):
    """URL pública do Elementum para reproduzir um magnet."""
    return "plugin://%s/play?uri=%s" % (ELEMENTUM_ID, urllib.parse.quote(magnet, safe=""))


# ---------------------------------------------------------------------------
# Elenco via TMDB (api.themoviedb.org)
# ---------------------------------------------------------------------------
# O quadro "Elenco" do diálogo de informações usa o cast da tag do
# ListItem. O site não expõe elenco, então buscamos os créditos no
# TMDB (mesma API dos scrapers metadata.themoviedb.org.python):
# por IMDb ID exato quando a página de detalhe o expõe, com busca por
# título/ano como reserva. A chave sai da configuração própria
# (opcional, "tmdb_api_key") ou das chaves públicas embutidas nos
# scrapers do Team Kodi (filmes e TV têm chaves distintas).
_TMDB_API_BASE = "https://api.themoviedb.org/3"
_TMDB_KEY_MOVIE = "f090bb54758cabf231fb605d3e3e0468"
_TMDB_KEY_TV = "af3a53eb387d57fc935e9128468b1899"
_tmdb_id_cache = {}
_cast_cache = {}


def get_tmdb_api_key(kind="movie"):
    addon = _addon()
    if addon is not None:
        try:
            configured = (addon.getSetting("tmdb_api_key") or "").strip()
            if configured:
                return configured
        except Exception:
            pass
    return _TMDB_KEY_TV if kind == "tv" else _TMDB_KEY_MOVIE


def _tmdb_get_json(path, kind):
    """GET JSON na API do TMDB; {} em qualquer falha (nunca levanta)."""
    url = "%s%s%sapi_key=%s&language=pt-BR" % (
        _TMDB_API_BASE, path, "&" if "?" in path else "?",
        urllib.parse.quote(get_tmdb_api_key(kind)))
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode("utf-8", "ignore"))
    except Exception as exc:
        log("TMDB falhou (%s): %r" % (path[:60], exc))
        return {}


def _tmdb_id_from_imdb(imdb_id, kind):
    """ID TMDB (filme ou série) a partir do IMDb ID, com cache."""
    cache_key = (kind, imdb_id)
    if cache_key in _tmdb_id_cache:
        return _tmdb_id_cache[cache_key]
    result_key = "movie_results" if kind == "movie" else "tv_results"
    data = _tmdb_get_json(
        "/find/%s?external_source=imdb_id" % urllib.parse.quote(imdb_id), kind)
    results = data.get(result_key) or []
    tmdb_id = int(results[0]["id"]) if results and results[0].get("id") else 0
    _tmdb_id_cache[cache_key] = tmdb_id
    return tmdb_id


def _tmdb_search_id(title, year, kind):
    """Primeiro resultado de busca no TMDB por título/ano, com cache."""
    cache_key = (kind, "search", title, str(year or ""))
    if cache_key in _tmdb_id_cache:
        return _tmdb_id_cache[cache_key]
    endpoint = "/search/movie" if kind == "movie" else "/search/tv"
    params = {"query": title}
    if year:
        params["year" if kind == "movie" else "first_air_date_year"] = str(year)[:4]
    # _tmdb_get_json já acrescenta api_key/language.
    path = endpoint + "?" + urllib.parse.urlencode(params)
    data = _tmdb_get_json(path, kind)
    results = data.get("results") or []
    tmdb_id = int(results[0]["id"]) if results and results[0].get("id") else 0
    _tmdb_id_cache[cache_key] = tmdb_id
    return tmdb_id


def fetch_tmdb_cast(detail, source=None):
    """Elenco do TMDB como [(nome, papel, ordem, thumb), ...] (máx. 20).

    Filme: créditos do filme. Série: créditos principais; episódio:
    créditos do episódio (elenco principal participante), caindo para
    os créditos da série se o episódio não tiver elenco listado.
    Qualquer falha retorna [] (o diálogo abre sem quadro de elenco).
    """
    if not detail:
        return []
    is_series = bool(detail.get("is_series"))
    kind = "tv" if is_series else "movie"
    season_num = (source or {}).get("season") or detail.get("season", 0)
    episode_num = (source or {}).get("episode", 0)
    cache_key = (kind, detail.get("imdb_id", ""), detail.get("title", ""),
                 season_num, episode_num)
    if cache_key in _cast_cache:
        return _cast_cache[cache_key]

    cast = []
    try:
        tmdb_id = 0
        if detail.get("imdb_id"):
            tmdb_id = _tmdb_id_from_imdb(detail["imdb_id"], kind)
        if not tmdb_id:
            search_title = detail.get("tvshowtitle") or detail.get("title", "")
            tmdb_id = _tmdb_search_id(search_title, detail.get("year", ""), kind)
        if tmdb_id:
            if is_series and episode_num and season_num:
                data = _tmdb_get_json(
                    "/tv/%d/season/%d/episode/%d/credits" % (tmdb_id, season_num, episode_num),
                    kind)
                cast = data.get("cast") or data.get("guest_stars") or []
            if not cast:
                endpoint = "/tv/%d/credits" % tmdb_id if is_series \
                    else "/movie/%d/credits" % tmdb_id
                cast = _tmdb_get_json(endpoint, kind).get("cast") or []
    except Exception as exc:
        log("fetch_tmdb_cast falhou: %r" % (exc,))
        cast = []

    result = []
    for person in sorted(cast, key=lambda p: p.get("order", 999))[:20]:
        name = (person.get("name") or "").strip()
        if not name:
            continue
        profile = person.get("profile_path") or ""
        thumb = "https://image.tmdb.org/t/p/w185%s" % profile if profile else ""
        result.append((name, (person.get("character") or "").strip(),
                       int(person.get("order", 0)), thumb))
    _cast_cache[cache_key] = result
    return result


def apply_cast(item, cast_list):
    """Aplica o elenco [(nome, papel, ordem, thumb)] na tag do ListItem."""
    if not cast_list:
        return
    try:
        actors = [xbmc.Actor(name, role, order, thumb)
                  for name, role, order, thumb in cast_list]
        item.getVideoInfoTag().setCast(actors)
        return
    except Exception:
        pass
    try:
        item.setCast([(name, role) for name, role, _order, _thumb in cast_list])
    except Exception:
        pass


def elementum_installed():
    if xbmcaddon is None:
        return False
    try:
        addon = xbmcaddon.Addon(ELEMENTUM_ID)
        return bool(addon.getAddonInfo("name"))
    except Exception:
        return False


def _dn_quality(dn):
    """Qualidade (1080p, 720p, 2160p...) presente no dn do magnet."""
    found = re.findall(r"\b(2160p|1080p|720p|480p)\b", dn or "", re.I)
    return found[-1].lower() if found else ""


def _dn_episode(dn):
    """'S03E05-06' do dn -> 'Episódio 05 ao 06'; temporada -> 'Temporada completa'."""
    match = re.search(r"\bS(\d{1,2})E(\d{1,3})(?:-|e)(\d{1,3})?\b", dn or "", re.I)
    if match:
        first = match.group(2).zfill(2)
        if match.group(3):
            return "Episódio %s ao %s" % (first, match.group(3).zfill(2))
        return "Episódio %s" % first
    match = re.search(r"\bS(\d{1,2})E(\d{1,3})\b", dn or "", re.I)
    if match:
        return "Episódio %s" % match.group(2).zfill(2)
    if re.search(r"\bS\d{1,2}(?![\dEe])\b", dn or "", re.I) or \
            re.search(r"\d+[ªa]\s*temporada", dn or "", re.I):
        return "Temporada completa"
    return ""


def _season_from_title(title, page_url=""):
    """'Arcanjo Renegado 5ª Temporada' -> (5, 'Arcanjo Renegado').

    Sem marcador de temporada no título, usa o slug da URL
    (``-5-temporada``) e devolve o título como está.
    """
    title_text = (title or "").strip()
    match = re.search(r"^(.*?)\s+(\d+)[ªº]?\s*Temporada\s*$", title_text, re.I)
    if match:
        return int(match.group(2)), match.group(1).strip()
    slug_match = re.search(r"-(\d+)-temporada/?$",
                           urllib.parse.urlparse(page_url or "").path or "", re.I)
    if slug_match:
        return int(slug_match.group(1)), title_text
    return 0, title_text


def _source_episode_numbers(episode_label, dn):
    """(season, episode_start, episode_end) de uma fonte de série.

    Prioridade para o rótulo da página ("Episódio 01 ao 05"); depois
    para o dn do magnet (S05E06-10, S01.E03.E04, pack S03...).
    Valores 0 quando não aplicável.
    """
    match = re.search(r"EPIS[ÓO]DIO\s+(\d+)(?:\s*(?:ao|e|-)\s*(\d+))?",
                      episode_label or "", re.I)
    if match:
        start = int(match.group(1))
        return 0, start, int(match.group(2) or start)
    match = re.search(r"S(\d{1,2})[\s.\-]*E0*(\d{1,3})"
                      r"(?:[\s.\-]*[-eE][\s.\-]*0*(\d{1,3}))?", dn or "", re.I)
    if match:
        start = int(match.group(2))
        return int(match.group(1)), start, int(match.group(3) or start)
    match = re.search(r"\bS(\d{1,2})(?![\dEe])|(\d+)[ªa]\s*temporada", dn or "", re.I)
    if match:
        return int(match.group(1) or match.group(2)), 0, 0
    return 0, 0, 0


# ---------------------------------------------------------------------------
# Parsing do site
# ---------------------------------------------------------------------------

def _clean(text):
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _clean_label(text):
    """_clean + aperta espaços ao redor de colchetes (ex.: '[ 2.98 GB ]')."""
    text = _clean(text)
    text = re.sub(r"\[\s+", "[", text)
    text = re.sub(r"\s+\]", "]", text)
    text = re.sub(r"\s+,", ",", text)
    return text.strip()


def _first(pattern, text, flags=0):
    match = re.search(pattern, text, flags)
    return match.group(1) if match else ""


def parse_listing(page_html):
    """Extrai os cards do catálogo de uma página de listagem.

    Estrutura de cada card no site::

        <article class="pc-card"><a href="/SLUG/">
          <div class="pc-poster">
            <img src="https://www.xfilme8.com/xbrimage/..." alt="Título (2026)">
            <span class="pc-kind filme">FILME</span>...</div>
          <div class="pc-card-info"><h3>Título (2026)</h3>
            <div class="pc-card-meta"><span class="pc-year">...2026</span>
              <span>1080P</span><span class="pc-star">★ 6.5</span></div>
    """
    base = get_base_url()
    items = []
    seen = set()
    for block in re.findall(r'<article class="pc-card">(.*?)</article>', page_html, re.S):
        href = _first(r'<a href="([^"]+)"', block)
        if not href:
            continue
        slug_match = re.match(r"^/([^/]+)/?$", href)
        if not slug_match or slug_match.group(1) in (
                "categoria", "page", "buscar", "como-baixar", "pagina-de-pedidos"):
            continue
        url = urllib.parse.urljoin(base + "/", href)
        if url in seen:
            continue
        title = _clean(_first(r"<h3[^>]*>(.*?)</h3>", block, re.S))
        if not title:
            title = _clean(_first(r'<img[^>]+alt="([^"]+)"', block))
        if not title:
            continue
        seen.add(url)

        year_match = re.search(r"\((\d{4})\)\s*$", title)
        year = year_match.group(1) if year_match else _first(
            r'<span class="pc-year">(?:(?!</span>).)*?(\d{4})\s*</span>', block, re.S)
        if year_match:
            title = title[:year_match.start()].strip()

        kind = _clean(_first(r'<span class="pc-kind[^>]*>(.*?)</span>', block, re.S)).lower()
        quality = _clean(_first(r'class="pc-card-meta">(?:(?!</div>).)*?<span>([^<]+)</span>',
                                block, re.S))
        rating = _first(r'pc-star">★\s*([\d.]+)', block)
        items.append(
            {
                "title": title,
                "url": url,
                "poster": _first(r'<img[^>]+src="([^"]+)"', block),
                "rating": rating,
                "year": year,
                "quality": quality,
                "is_series": "s" in kind[:1] or "serie" in kind or "série" in kind,
            }
        )
    return items


_INFO_LABELS = [
    "Título Traduzido", "Título Original", "Ano de Lançamento", "Gênero",
    "Formato", "Qualidade", "Idioma", "Legenda", "Duração", "Tamanho", "Servidor",
]


def _info_fields(page_html):
    """Ficha técnica da página de detalhe (linhas xbr-model-info-row).

    Cada linha é ``<span>Rótulo</span><strong>Valor</strong>``; ler as
    linhas diretamente evita que os scripts ofuscados da página poluam
    os valores (acontece, por exemplo, no último campo, "Servidor").
    """
    start = page_html.find("xbr-model-info-card")
    if start < 0:
        return {}
    segment = page_html[start:start + 30000]
    fields = {}
    for label, value in re.findall(
            r"<span>([^<]+)</span>\s*<strong>(.*?)</strong>", segment, re.S):
        label = _clean(label)
        value = _clean_label(value)
        if label in _INFO_LABELS and value and label not in fields:
            fields[label] = value
    if fields:
        return fields
    end = page_html.find("xbr-model-download-card", start)
    segment = page_html[start:end if end > start else start + 30000]
    segment = re.sub(r"<script.*?</script>", " ", segment, flags=re.S | re.I)
    text = _clean_label(segment)
    # Remove o cabeçalho da seção, se presente no texto limpo.
    text = re.sub(r"^.*?INFORMAÇÕES (?:DO FILME|DA SÉRIE)\s*", "", text)

    fields = {}
    positions = []
    for label in _INFO_LABELS:
        match = re.search(re.escape(label) + r"\s+", text)
        if match:
            positions.append((match.start(), match.end(), label))
    positions.sort()
    for index, (_, value_start, label) in enumerate(positions):
        value_end = positions[index + 1][0] if index + 1 < len(positions) else len(text)
        value = text[value_start:value_end].strip(" :")
        if value and label not in fields:
            fields[label] = value
    return fields


def _parse_sources(page_html, fallback_label=""):
    """Coleta as fontes das seções de download e monta o rótulo de cada uma.

    Aceita os dois formatos de link do site: ``magnet:`` direto e o
    ``?go=p2.<token>`` codificado (resolvido via ``resolve_go_url``;
    se a resolução falhar, a fonte fica com ``magnet=""`` e o ``?go=``
    guardado em ``go_url`` para nova tentativa no ``play``).
    """
    sources = []
    seen = set()

    def build_label(head, p_label, episode, quality, xl, dn):
        parts = []

        def add(part):
            if part and part.lower() not in [p.lower() for p in parts]:
                parts.append(part)

        if episode:
            add(episode)
        if head and head.lower() != "download":
            add(head.title())
        if p_label:
            add(p_label)
        elif quality:
            add(quality)
        elif not episode:
            add(_dn_episode(dn))
        label = " • ".join(parts)
        if label.lower() in ("", "download", "torrent") and fallback_label:
            label = fallback_label
        if xl and not re.search(r"\d+(?:[.,]\d+)?\s*(?:GB|MB)\b", label):
            label = "%s (%s)" % (label, xl) if label else xl
        return label or "Torrent"

    sections = re.findall(
        r'<section class="xbr-model-download-card[^>]*>(.*?)</section>', page_html, re.S)
    if not sections:
        # Layout inesperado: usa todos os links da página com rótulo do dn.
        sections = [page_html]

    for sec in sections:
        head = _clean(_first(r"<h2[^>]*>(.*?)</h2>", sec, re.S))
        anchors = list(re.finditer(
            r'href="([^"]+)"[^>]*>(.*?)</a>', sec, re.S))
        for anchor in anchors:
            href = anchor.group(1)
            if href.startswith("magnet:?"):
                go_url = ""
                magnet = href
            elif "?go=" in href:
                go_url = urllib.parse.urljoin(get_base_url() + "/", href)
                magnet = resolve_go_url(go_url)
            else:
                continue
            dedupe_key = magnet or go_url
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)

            before = sec[:anchor.start()]
            # Rótulo de filme: último <p> de qualidade antes do botão.
            p_label = ""
            for p_text in re.findall(r"<p[^>]*>(.*?)</p>", before, re.S):
                candidate = _clean_label(p_text)
                upper = candidate.upper()
                if "MAGNET LINK" in upper:
                    continue
                if re.search(r"\bGB\b|\bMB\b|WEB-DL|BLURAY|2160|1080|720|4K", upper):
                    p_label = candidate
            # Rótulo de série: "EPISÓDIO 01 ao 02:" no texto anterior.
            before_text = _clean(before)
            episodes = re.findall(
                r"(EPIS[ÓO]DIO\s+\d+(?:\s*(?:ao|e|-)\s*\d+)?)\s*:?",
                before_text, re.I)
            episode = episodes[-1].lower().strip(" :").capitalize() if episodes else ""

            minfo = magnet_info(magnet) if magnet else {"dn": "", "xl": ""}
            dn = minfo["dn"]
            if not episode and not p_label:
                episode = _dn_episode(dn)
            # Qualidade: botão (séries) ou dn; filmes já têm no p_label.
            button = _clean(anchor.group(2))
            if "MAGNET" in button.upper() or len(button) > 12:
                button = ""
            quality = (button or _dn_quality(dn)).upper()

            src_season, src_episode, src_episode_end = _source_episode_numbers(episode, dn)
            sources.append({
                "label": build_label(head, p_label, episode, quality, minfo["xl"], dn),
                "magnet": magnet,
                "go_url": go_url,
                "dn": dn,
                "size": minfo["xl"],
                "season": src_season,
                "episode": src_episode,
                "episode_end": src_episode_end,
            })
    return sources


def parse_detail(page_html, page_url=""):
    """Extrai metadados e fontes (magnets) de uma página de detalhe."""
    title = _clean(_first(r'<meta property="og:title" content="([^"]+)"', page_html))
    if not title:
        title = _clean(_first(r"<h1[^>]*>(.*?)</h1>", page_html, re.S))

    fields = _info_fields(page_html)

    plot = _clean(_first(
        r'class="xbr-model-synopsis"[^>]*>.*?<p[^>]*>(.*?)</p>', page_html, re.S))
    if not plot:
        plot = _clean(_first(r'<meta name="description" content="([^"]+)"', page_html))
        plot = re.sub(r"^(?:Filme|Série):.*?–\s*", "", plot)

    year_match = re.search(r"\((\d{4})\)\s*$", title)
    year = fields.get("Ano de Lançamento") or (year_match.group(1) if year_match else "")
    if year_match:
        title = title[:year_match.start()].strip()

    genres = [g.strip() for g in fields.get("Gênero", "").split(",") if g.strip()]
    rating = _first(r'class="[^"]*imdb-score[^"]*">\s*([\d.,]+)\s*<', page_html)
    if not rating:
        rating = _first(r"★\s*([\d.,]+)\s*/10", _clean(
            re.sub(r"<script.*?</script>", " ", page_html, flags=re.S | re.I)))

    duration = 0
    match = re.match(r"(?:(\d+)\s*h)?\s*(?:(\d+)\s*min)?", fields.get("Duração", ""), re.I)
    if match and (match.group(1) or match.group(2)):
        duration = int(match.group(1) or 0) * 3600 + int(match.group(2) or 0) * 60

    extras = []
    for label in ("Formato", "Qualidade", "Idioma", "Legenda", "Tamanho"):
        value = fields.get(label, "")
        if value and not re.fullmatch(r"[–\-]\s*(?:GB|MB)?", value):
            extras.append("%s: %s" % (label, value))
    if extras:
        plot = (plot + "\n\n" + " • ".join(extras)).strip() if plot else " • ".join(extras)

    sources = _parse_sources(page_html, fallback_label=title)
    visible = re.sub(r"<script.*?</script>", " ", page_html, flags=re.S | re.I)
    og_description = _clean(_first(
        r'<meta property="og:description" content="([^"]+)"', page_html))
    is_series = bool(
        "INFORMAÇÕES DA SÉRIE" in visible
        or og_description.startswith("Série:")
        or any(re.search(r"\bS\d{1,2}E\d{1,3}\b", s["dn"], re.I) for s in sources)
        or re.search(r"-\d+-temporada/?$", urllib.parse.urlparse(page_url).path or "", re.I)
    )

    season_num, tvshow_title = _season_from_title(title, page_url)
    if not is_series:
        tvshow_title = title
    trailer_id = _first(r"youtube\.com/embed/([\w-]{6,})", page_html)

    return {
        "title": title,
        "url": page_url,
        "poster": _first(r'<meta property="og:image" content="([^"]+)"', page_html),
        "plot": plot,
        "year": year,
        "genres": genres,
        "duration": duration,
        "rating": rating,
        "audio": fields.get("Idioma", ""),
        "quality": fields.get("Qualidade", ""),
        "is_series": is_series,
        "sources": sources,
        # IDs e temporada para a tag do ListItem (integração com os
        # scrapers metadata.themoviedb.org.python / tvshows): o site
        # expõe o link do IMDb na página de detalhe e o trailer.
        "imdb_id": _first(r"imdb\.com/title/(tt\d{7,8})", page_html),
        "trailer": "https://www.youtube.com/watch?v=%s" % trailer_id if trailer_id else "",
        "originaltitle": fields.get("Título Original", ""),
        "season": season_num,
        "tvshowtitle": tvshow_title,
    }


def listing_url(path, query_string, page):
    """Monta a URL de uma listagem.

    ``path`` vazio = lançamentos (home); ``categoria/<slug>`` e
    ``buscar`` (esta sem paginação: ``/buscar/?s=...``).
    A paginação do site é ``/<path>/page/N/``.
    """
    base = get_base_url()
    if path == "buscar":
        return base + "/buscar/?" + query_string if query_string else base + "/buscar/"
    prefix = base + ("/" + path.strip("/") if path else "")
    if page and int(page) > 1:
        prefix += "/page/%d/" % int(page)
    else:
        prefix += "/"
    return prefix + "?" + query_string if query_string else prefix


def has_next_page(page_html, page):
    """True se a paginação contém o link para a página seguinte."""
    return ("/page/%d/" % (int(page) + 1)) in page_html


# ---------------------------------------------------------------------------
# Estado "assistido" (persistente no perfil do addon)
# ---------------------------------------------------------------------------
# Itens de plugin não entram na biblioteca de vídeo do Kodi, então guardamos
# nós mesmos quais títulos/episódios foram marcados como assistidos, num
# watched.json dentro de addon_data. Chave de título = URL da página de
# detalhes; chave de fonte/episódio = hash btih do magnet (estável mesmo se
# os trackers do magnet mudarem; chaves antigas com o magnet completo são
# normalizadas para o hash ao carregar).

def _watched_candidates():
    """Caminhos possíveis do watched.json, sem duplicados.

    Prefere xbmcvfs.translatePath (API atual do Kodi) e também aceita o
    antigo xbmc.translatePath. Na leitura, todos os candidatos que
    existirem são mesclados — assim uma marcação antiga não se perde se
    uma versão do Kodi traduzir o special://profile de outra forma.
    """
    rel = "special://profile/addon_data/%s/watched.json" % ADDON_ID
    candidates = []
    try:
        import xbmcvfs
    except Exception:
        xbmcvfs = None
    modules = [m for m in (xbmcvfs, xbmc) if m is not None]
    for module in modules:
        try:
            translated = module.translatePath(rel)
        except Exception:
            continue
        if translated and not translated.startswith("special://") \
                and translated not in candidates:
            candidates.append(translated)
    return candidates


def watched_path():
    """Caminho principal (escrita) do arquivo de assistidos."""
    return _watched_candidates()[0]


def _normalize_watched_key(key):
    """Chaves de fonte são guardadas pelo hash btih, não pelo magnet inteiro.

    Tolera também chave gravada percent-encoded (magnet%3A%3Fxt%3D...),
    caso a invocação via menu de contexto a tenha passado assim.
    """
    if not key:
        return key
    candidate = key
    lowered = candidate.lower()
    if lowered.startswith("magnet%3a") or "%3axt%3d" in lowered[:80]:
        try:
            candidate = urllib.parse.unquote(candidate)
        except Exception:
            pass
    if candidate.startswith("magnet:"):
        return magnet_hash(candidate)
    return candidate


def load_watched():
    """Conjunto de assistidos contendo TODAS as formas de cada chave.

    Inclui a chave como gravada, a decodificada (unquote) e a normalizada
    (hash btih para magnets). Assim, comparações por magnet completo, por
    hash ou por URL continuam casando com marcações gravadas por versões
    antigas do addon, em qualquer formulação. Se encontrar chave antiga
    (magnet completo/codificado), o arquivo é regravado já normalizado.
    """
    data = _load_watched_dict()
    if not data:
        return set()
    result = set()
    migrated = {}
    needs_migration = False
    for raw_key, stamp in data.items():
        normalized = _normalize_watched_key(raw_key)
        if normalized != raw_key:
            needs_migration = True
        result.add(raw_key)
        result.add(normalized)
        try:
            result.add(urllib.parse.unquote(raw_key))
        except Exception:
            pass
        migrated[normalized] = stamp
    if needs_migration:
        try:
            _write_watched_dict(migrated)
        except Exception:
            pass
    return result


def _load_watched_dict():
    """Mescla os watched.json de todos os caminhos candidatos."""
    merged = {}
    for path in _watched_candidates():
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception:
            continue
        watched = data.get("watched", {})
        if isinstance(watched, dict):
            merged.update(watched)
        else:
            for key in watched:
                merged.setdefault(key, 0)
    return merged


def _write_watched_dict(data):
    # Grava em todos os caminhos candidatos (no Kodi real xbmcvfs e xbmc
    # traduzem para o mesmo arquivo, então é uma escrita só; se um dia
    # divergirem, nenhuma leitura perde a marcação). Falha só se todos falharem.
    errors = []
    for path in _watched_candidates():
        try:
            folder = os.path.dirname(path)
            if folder and not os.path.isdir(folder):
                os.makedirs(folder)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"watched": data}, handle, ensure_ascii=False, indent=1)
        except Exception as exc:
            errors.append(exc)
    if errors and len(errors) == len(_watched_candidates()):
        raise errors[-1]


def set_watched(key, watched):
    """Marca (True) ou desmarca (False) uma chave, salvando no disco."""
    if not key:
        return watched
    key = _normalize_watched_key(key)
    data = _load_watched_dict()
    # Remove também formulações antigas da mesma chave (ex.: magnet completo).
    for existing in [k for k in data if _normalize_watched_key(k) == key]:
        data.pop(existing, None)
    if watched:
        data[key] = int(time.time())
    try:
        _write_watched_dict(data)
    except Exception as exc:
        log("Não foi possível salvar os assistidos: %r" % (exc,))
    return watched


def is_watched(key):
    if not key:
        return False
    watched = load_watched()
    if key in watched or _normalize_watched_key(key) in watched:
        return True
    try:
        return urllib.parse.unquote(key) in watched
    except Exception:
        return False


def sync_title_watched(detail_url):
    """Reavalia a marcação do título a partir das suas fontes.

    Filme: basta uma qualidade assistida. Série: só quando todos os
    episódios da temporada estiverem assistidos.
    """
    if not detail_url:
        return
    try:
        detail = parse_detail(fetch_html(detail_url), detail_url)
    except Exception:
        return
    sources = detail["sources"]
    if not sources:
        return
    watched = load_watched()
    is_episode = bool(re.search(r"S\d{1,2}E\d{1,2}", sources[0].get("dn", ""), re.I))
    def _source_watched(source):
        return _source_key(source) in watched or \
            (source.get("magnet") and source["magnet"] in watched)

    if is_episode:
        done = all(_source_watched(source) for source in sources)
    else:
        done = any(_source_watched(source) for source in sources)
    if done != (detail_url in watched):
        set_watched(detail_url, done)


def mark_watched(params):
    """Alterna o estado de assistido e recarrega a tela atual."""
    key = params.get("key", [""])[0]
    if not key:
        return
    new_state = not is_watched(key)
    set_watched(key, new_state)
    if params.get("kind", [""])[0] == "source":
        sync_title_watched(params.get("url", [""])[0])
    if new_state:
        notify(get_string(30032, "Marcado como assistido"))
    else:
        notify(get_string(30033, "Removido dos assistidos"))
    refresh = params.get("refresh", [""])[0]
    try:
        if refresh:
            xbmc.executebuiltin("Container.Update(%s,replace)" % refresh)
        else:
            xbmc.executebuiltin("Container.Refresh")
    except Exception:
        pass


def current_dir_url():
    return sys.argv[0] + (sys.argv[2] if len(sys.argv) > 2 else "")


# ---------------------------------------------------------------------------
# Interface Kodi
# ---------------------------------------------------------------------------

def build_url(handle_url, **kwargs):
    query = urllib.parse.urlencode({k: v for k, v in kwargs.items() if v not in ("", None)})
    return "%s?%s" % (handle_url, query)


def apply_video_info(item, info):
    """Aplica os infolabels de vídeo na tag do item.

    Kodi 20+: setters do InfoTagVideo (``setTitle``, ``setMediaType``,
    ``setUniqueIDs`` etc.) — ``ListItem.setInfo()`` e
    ``ListItem.setUniqueIDs()`` são depreciados nessas versões e
    emitem warning no log. Kodi < 20: fallback para ``setInfo()``
    (única API disponível). Cada setter é protegido individualmente
    para um campo não suportado não derrubar os demais.
    """
    if not info:
        return
    tag = None
    try:
        tag = item.getVideoInfoTag()
    except Exception:
        tag = None
    if tag is not None and hasattr(tag, "setTitle") and hasattr(tag, "setUniqueIDs"):
        def _set(method_name, *args):
            try:
                getattr(tag, method_name)(*args)
            except Exception:
                pass

        if info.get("title"):
            _set("setTitle", info["title"])
        if info.get("mediatype"):
            _set("setMediaType", info["mediatype"])
        if info.get("originaltitle"):
            _set("setOriginalTitle", info["originaltitle"])
        if info.get("tvshowtitle"):
            _set("setTvShowTitle", info["tvshowtitle"])
        if info.get("plot"):
            _set("setPlot", info["plot"])
        if info.get("year"):
            _set("setYear", int(info["year"]))
        if info.get("genre"):
            genres = info["genre"] if isinstance(info["genre"], (list, tuple)) \
                else [info["genre"]]
            _set("setGenres", list(genres))
        if info.get("duration"):
            _set("setDuration", int(info["duration"]))
        if info.get("rating") is not None:
            _set("setRating", float(info["rating"]), 0, "imdb", True)
        if info.get("playcount"):
            _set("setPlaycount", int(info["playcount"]))
        if info.get("trailer"):
            _set("setTrailer", info["trailer"])
        if info.get("season"):
            _set("setSeason", int(info["season"]))
        if info.get("episode"):
            _set("setEpisode", int(info["episode"]))
        if info.get("imdbnumber"):
            _set("setUniqueIDs", {"imdb": info["imdbnumber"]}, "imdb")
        return
    try:
        item.setInfo("Video", info)
    except Exception:
        pass


def make_list_item(label, path_url="", thumb="", fanart="", info=None, is_playable=False,
                   context_items=None, cast=None):
    item = xbmcgui.ListItem(label=label, path=path_url)
    art = {}
    if thumb:
        art["thumb"] = thumb
        art["poster"] = thumb
    elif addon_icon():
        art["thumb"] = addon_icon()
    if fanart:
        art["fanart"] = fanart
    if art:
        item.setArt(art)
    if is_playable:
        item.setProperty("IsPlayable", "true")
    if info:
        apply_video_info(item, info)
    if cast:
        apply_cast(item, cast)
    if context_items:
        try:
            item.addContextMenuItems(context_items)
        except Exception:
            pass
    return item


def add_item(handle, label, action, folder=True, thumb="", fanart="", info=None,
             item_url=None, watched_key="", watched_url="", watched_kind="",
             info_context=None, cast=None, **params):
    # item_url permite apontar o item direto para outro addon (ex.: a URL
    # plugin:// do Elementum); sem ela, usa a URL deste addon com os params.
    url = item_url or build_url(sys.argv[0], action=action, **params)
    watched = is_watched(watched_key) if watched_key else False
    # Itens que não são pastas PRECISAM da propriedade IsPlayable: sem ela o
    # Kodi trata o clique como navegação de pasta e ignora o item (o vídeo só
    # toca pelo "Reproduzir" do menu de contexto).
    context_items = []
    if info_context is not None:
        # Entrada explícita de informações (TMDB): abre o diálogo de
        # informações do Kodi com a tag completa deste título; o botão
        # Atualizar do diálogo usa o scraper metadata.themoviedb.org.python
        # (filmes) / metadata.tvshows... (séries), associado ao conteúdo.
        info_ctx_url = build_url(sys.argv[0], action="tmdb_info", **info_context)
        context_items.append(
            (get_string(30040, "Informações (TMDB)"), "RunPlugin(%s)" % info_ctx_url))
    if watched_key:
        # Menu de contexto: marcar/desmarcar como assistido (persiste no
        # perfil do addon e recarrega a tela para mostrar/ocultar o [Visto]).
        if watched:
            ctx_label = get_string(30031, "Desmarcar como assistido")
        else:
            ctx_label = get_string(30030, "Marcar como assistido")
        ctx_url = build_url(
            sys.argv[0],
            action="mark_watched",
            key=watched_key,
            url=watched_url,
            kind=watched_kind,
            refresh=current_dir_url(),
        )
        context_items.append((ctx_label, "RunPlugin(%s)" % ctx_url))
        if watched:
            # Nada de "✓" (U+2713) no rótulo: a fonte de vários temas não tem
            # esse glifo e o Kodi mostra um retângulo. Texto puro funciona em
            # qualquer tema; o tick gráfico continua vindo do playcount=1.
            label = "[Visto] " + label
    item = make_list_item(label, url, thumb, fanart, info,
                          is_playable=not folder,
                          context_items=context_items or None, cast=cast)
    xbmcplugin.addDirectoryItem(handle, url, item, isFolder=folder)
    return item


def video_info(item, title="", plot="", year="", genres=None, duration=0, rating="", poster="",
               watched=False, mediatype="", imdb_id="", trailer="", originaltitle="",
               season=0, episode=0, tvshowtitle=""):
    """Infolabels do item.

    ``mediatype``/``imdbnumber``/``season``/``episode``/``tvshowtitle``
    são o que o Kodi usa para dirigir a opção "Informações" (diálogo
    de informações do vídeo) e o botão Atualizar/Refresh, que chama o
    scraper associado ao conteúdo — o metadata.themoviedb.org.python
    para filmes e o metadata.tvshows.themoviedb.org.python para
    séries/episódios (busca por IMDb ID exato quando disponível).
    """
    info = {"title": title or item["title"]}
    if mediatype:
        info["mediatype"] = mediatype
    if watched:
        # playcount >= 1 é o sinal padrão que os temas do Kodi usam para
        # exibir o ícone/tick de "assistido" sobre o pôster.
        info["playcount"] = 1
    if plot:
        info["plot"] = plot
    if year:
        try:
            info["year"] = int(re.sub(r"\D", "", str(year))[:4])
        except (TypeError, ValueError):
            pass
    if genres:
        info["genre"] = genres
    if duration:
        info["duration"] = duration
    if rating:
        try:
            info["rating"] = float(str(rating).replace(",", "."))
        except ValueError:
            pass
    if imdb_id:
        info["imdbnumber"] = imdb_id
    if trailer:
        info["trailer"] = trailer
    if originaltitle and originaltitle.lower() != info["title"].lower():
        info["originaltitle"] = originaltitle
    if tvshowtitle and mediatype in ("tvshow", "season", "episode"):
        info["tvshowtitle"] = tvshowtitle
    if season:
        info["season"] = int(season)
    if episode:
        info["episode"] = int(episode)
    return info


def listing_item_info(item, watched=False):
    """Infolabels de um card de listagem (filme ou temporada/série)."""
    season_num, tvshow_title = _season_from_title(item["title"])
    if item.get("is_series"):
        mediatype = "season" if season_num else "tvshow"
    else:
        mediatype = "movie"
        tvshow_title = ""
    return video_info(item, title=item["title"], year=item["year"], rating=item["rating"],
                      watched=watched, mediatype=mediatype, season=season_num,
                      tvshowtitle=tvshow_title)


def detail_item_info(detail, source=None, watched=False):
    """Infolabels de uma fonte da página de detalhe, por tipo de mídia."""
    if detail.get("is_series"):
        season_num = (source or {}).get("season") or detail.get("season", 0)
        episode_num = (source or {}).get("episode", 0)
        if episode_num:
            mediatype = "episode"
        elif season_num:
            mediatype = "season"
        else:
            mediatype = "tvshow"
        tvshow_title = detail.get("tvshowtitle") or detail["title"]
    else:
        season_num = 0
        episode_num = 0
        mediatype = "movie"
        tvshow_title = ""
    return video_info(
        detail,
        title=detail["title"],
        plot=detail["plot"],
        year=detail["year"],
        genres=detail["genres"],
        duration=detail["duration"],
        rating=detail["rating"],
        watched=watched,
        mediatype=mediatype,
        imdb_id=detail.get("imdb_id", ""),
        trailer=detail.get("trailer", ""),
        originaltitle=detail.get("originaltitle", ""),
        season=season_num,
        episode=episode_num,
        tvshowtitle=tvshow_title,
    )


def main_menu(handle):
    icon = addon_icon()
    entries = [
        (get_string(30001, "Lançamentos"), "list", {"path": "", "page": "1"}),
        (get_string(30002, "Filmes"), "list", {"path": "categoria/filmes", "page": "1"}),
        (get_string(30003, "Séries"), "list", {"path": "categoria/series-hd", "page": "1"}),
        (get_string(30004, "Por Gênero"), "genres", {}),
        (get_string(30005, "Por Qualidade"), "quality", {}),
        (get_string(30006, "Top Filmes"), "list", {"path": "categoria/top-filmes-hd", "page": "1"}),
        (get_string(30013, "Top Séries"), "list", {"path": "categoria/top-series-hd", "page": "1"}),
        (get_string(30007, "Lançamentos 2026"), "list", {"path": "categoria/2026", "page": "1"}),
        (get_string(30008, "Buscar"), "search", {}),
    ]
    for label, action, params in entries:
        add_item(handle, label, action, folder=True, thumb=icon, **params)
    xbmcplugin.setContent(handle, "videos")
    xbmcplugin.endOfDirectory(handle)


def genre_menu(handle):
    for label, slug in GENRES:
        add_item(handle, label, "list", folder=True, thumb=addon_icon(),
                 path="categoria/" + slug, page="1")
    xbmcplugin.setContent(handle, "videos")
    xbmcplugin.endOfDirectory(handle)


def quality_menu(handle):
    for label, slug in QUALITIES:
        add_item(handle, label, "list", folder=True, thumb=addon_icon(),
                 path="categoria/" + slug, page="1")
    xbmcplugin.setContent(handle, "videos")
    xbmcplugin.endOfDirectory(handle)


def show_listing(handle, path, query_string, page):
    page = int(page or 1)
    if path == "buscar":
        page = 1
    page_html = fetch_html(listing_url(path, query_string, page))
    items = parse_listing(page_html)
    if not items:
        notify(get_string(30010, "Nada encontrado nesta página."))
    if path in ("categoria/filmes", "categoria/top-filmes-hd"):
        content = "movies"
    elif path in ("categoria/series-hd", "categoria/top-series-hd"):
        content = "tvshows"
    else:
        content = "videos"
    xbmcplugin.setContent(handle, content)
    watched_keys = load_watched()

    for item in items:
        label = item["title"]
        suffix = []
        if item["year"]:
            suffix.append(item["year"])
        if item["quality"]:
            suffix.append(item["quality"].upper())
        if item["rating"] and item["rating"] not in ("N/D", "N/A"):
            suffix.append("IMDb " + item["rating"])
        if suffix:
            label = "%s (%s)" % (label, " • ".join(suffix))
        watched = item["url"] in watched_keys
        info = listing_item_info(item, watched=watched)
        add_item(handle, label, "detail", folder=True, thumb=item["poster"],
                 fanart=item["poster"], info=info, url=item["url"],
                 watched_key=item["url"], watched_kind="title",
                 info_context={"url": item["url"], "title": item["title"],
                               "year": item["year"], "poster": item["poster"]})

    if path != "buscar" and has_next_page(page_html, page):
        add_item(handle, get_string(30009, "Próxima página »"), "list", folder=True,
                 thumb=addon_icon(), path=path, query=query_string, page=str(page + 1))
    xbmcplugin.endOfDirectory(handle)


def show_detail(handle, url):
    page_html = fetch_html(url)
    detail = parse_detail(page_html, url)
    if not detail["sources"]:
        notify(get_string(30012, "Nenhum link de torrent encontrado nesta página."))
        xbmcplugin.setContent(handle, "videos")
        xbmcplugin.endOfDirectory(handle)
        return

    # Os itens passam pelo nosso action=play (marcados como playable):
    # é assim que conseguimos acompanhar o fim da reprodução e marcar o
    # episódio/filme como assistido automaticamente. O play() entrega o
    # magnet ao Elementum via setResolvedUrl e avisa se ele não existir.
    if not elementum_installed():
        notify(get_string(
            30011,
            "Elementum não encontrado. Instale o plugin.video.elementum para reproduzir.",
        ))

    xbmcplugin.setContent(handle, "tvshows" if detail["is_series"] else "videos")
    watched_keys = load_watched()
    for source in detail["sources"]:
        source_hash = _source_key(source)
        watched = source_hash in watched_keys or source["magnet"] in watched_keys
        info = detail_item_info(detail, source, watched=watched)
        add_item(
            handle,
            source["label"],
            "play",
            folder=False,
            thumb=detail["poster"],
            fanart=detail["poster"],
            info=info,
            magnet=source["magnet"] or source.get("go_url", ""),
            title=detail["title"],
            poster=detail["poster"],
            key=source_hash,
            url=url,
            refresh=current_dir_url(),
            watched_key=source_hash,
            watched_url=url,
            watched_kind="source",
            cast=fetch_tmdb_cast(detail, source),
            info_context={"url": url, "title": detail["title"], "year": detail["year"],
                          "poster": detail["poster"],
                          "magnet": source["magnet"] or source.get("go_url", ""),
                          "key": source_hash},
        )
    xbmcplugin.endOfDirectory(handle)


def _sleep_abort(monitor, seconds):
    """Espera `seconds` pelo Monitor do Kodi; True se o Kodi está encerrando."""
    try:
        if monitor is not None:
            return bool(monitor.waitForAbort(seconds))
        xbmc.sleep(int(seconds * 1000))
    except Exception:
        pass
    return False


def _wait_and_mark_watched(magnet, params):
    """Aguarda o fim da reprodução e marca como assistido quem terminou.

    Chamado logo depois do setResolvedUrl: o Kodi/Elementum reproduz em
    paralelo enquanto este script acompanha o Player. Marca ao parar se
    a reprodução chegou a pelo menos 90% do fim (ou durou muito tempo sem
    metadados de duração). Abrir e sair logo em seguida não marca.
    """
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
    while waited < 300:  # o Elementum pode demorar a começar o stream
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

    key = params.get("key", [""])[0] or magnet_hash(magnet)
    already = is_watched(key)
    set_watched(key, True)
    sync_title_watched(params.get("url", [""])[0])
    if not already:
        notify(get_string(30032, "Marcado como assistido"))
    refresh = params.get("refresh", [""])[0]
    try:
        if refresh:
            xbmc.executebuiltin("Container.Update(%s,replace)" % refresh)
    except Exception:
        pass


def play(handle, params):
    magnet = params.get("magnet", [""])[0]
    title = params.get("title", ["XFilmes"])[0]
    poster = params.get("poster", [""])[0]
    resolved = xbmcgui.ListItem(label=title, path="")
    if magnet.startswith("http"):
        # Link ?go= que não pôde ser resolvido na abertura do detalhe:
        # tenta seguir a cadeia (receitas.php -> subsnew.php) agora.
        magnet = resolve_go_url(magnet)
    if not magnet.startswith("magnet:?"):
        notify(get_string(30012, "Nenhum link de torrent encontrado nesta página."))
        xbmcplugin.setResolvedUrl(handle, False, resolved)
        return
    if not elementum_installed():
        notify(get_string(
            30011,
            "Elementum não encontrado. Instale o plugin.video.elementum para reproduzir.",
        ))
        xbmcplugin.setResolvedUrl(handle, False, resolved)
        return
    resolved.setPath(elementum_play_url(magnet))
    resolved.setProperty("IsPlayable", "true")
    if poster:
        resolved.setArt({"thumb": poster, "fanart": poster})
    apply_video_info(resolved, {"title": title})
    xbmcplugin.setResolvedUrl(handle, True, resolved)
    # O Kodi passa a reproduzir (via Elementum) enquanto este script
    # continua rodando: é aqui que marcamos como assistido ao terminar.
    _wait_and_mark_watched(magnet, params)


def tmdb_info(params):
    """Abre o diálogo de informações do Kodi para este título.

    Baixa a página de detalhe do site para montar a tag completa
    (mediatype, IMDb ID, temporada/episódio, sinopse, gêneros,
    duração, trailer e arte) e chama ``Dialog().info(item)``, que
    delega para o mesmo caminho da opção "Informações" embutida do
    Kodi (OnItemInfo) — incluindo o botão Atualizar/Refresh, executado
    pelo scraper associado ao conteúdo: metadata.themoviedb.org.python
    para filmes e metadata.tvshows.themoviedb.org.python para
    séries/episódios (o IMDb ID da tag casa o título exato no TMDB).
    O elenco também é buscado na API do TMDB (``fetch_tmdb_cast``) e
    aplicado na tag via ``setCast``, preenchendo o quadro "Elenco" do
    diálogo já na abertura.
    """
    detail_url = params.get("url", [""])[0]
    title_param = params.get("title", [""])[0]
    year_param = params.get("year", [""])[0]
    poster_param = params.get("poster", [""])[0]
    magnet_param = params.get("magnet", [""])[0]
    key_param = params.get("key", [""])[0]

    detail = None
    if detail_url:
        try:
            detail = parse_detail(fetch_html(detail_url), detail_url)
        except Exception as exc:
            log("tmdb_info: falha ao baixar detalhe: %r" % (exc,))

    target_magnet = magnet_param
    if target_magnet.startswith("http"):
        target_magnet = resolve_go_url(target_magnet)

    source = None
    if detail and detail["sources"]:
        wanted_hash = magnet_hash(target_magnet) if target_magnet else ""
        for candidate in detail["sources"]:
            if (wanted_hash and magnet_hash(candidate.get("magnet", "")) == wanted_hash) \
                    or (key_param and _source_key(candidate) == key_param):
                source = candidate
                break
        if source is None and len(detail["sources"]) == 1:
            source = detail["sources"][0]

    if detail:
        watched = is_watched(_source_key(source)) if source else is_watched(detail_url)
        info = detail_item_info(detail, source, watched=watched)
        label = detail["title"]
        poster = detail["poster"] or poster_param
    else:
        season_num, tvshow_title = _season_from_title(title_param)
        info = video_info({"title": title_param}, title=title_param, year=year_param,
                          mediatype="season" if season_num else "movie",
                          season=season_num, tvshowtitle=tvshow_title)
        label = title_param
        poster = poster_param

    if target_magnet.startswith("magnet:?"):
        path_url = build_url(sys.argv[0], action="play", magnet=target_magnet,
                             title=label, poster=poster,
                             key=key_param or magnet_hash(target_magnet),
                             url=detail_url, refresh=current_dir_url())
        is_playable = True
    elif detail_url:
        path_url = build_url(sys.argv[0], action="detail", url=detail_url)
        is_playable = False
    else:
        path_url = ""
        is_playable = False

    item = make_list_item(label, path_url, thumb=poster, fanart=poster, info=info,
                          is_playable=is_playable,
                          cast=fetch_tmdb_cast(detail, source) if detail else None)
    opened = False
    try:
        opened = bool(xbmcgui.Dialog().info(item))
    except Exception as exc:
        log("tmdb_info: Dialog.info falhou: %r" % (exc,))
    if not opened:
        notify(get_string(30041, "Nenhuma informação disponível."))


def router():
    if xbmcplugin is None:
        raise RuntimeError("Este addon deve ser executado dentro do Kodi.")
    handle = int(sys.argv[1])
    query = sys.argv[2].lstrip("?") if len(sys.argv) > 2 else ""
    params = urllib.parse.parse_qs(query)
    action = params.get("action", [""])[0]
    try:
        if action == "list":
            show_listing(handle, params.get("path", [""])[0],
                         params.get("query", [""])[0], params.get("page", ["1"])[0])
        elif action == "genres":
            genre_menu(handle)
        elif action == "quality":
            quality_menu(handle)
        elif action == "detail":
            show_detail(handle, params.get("url", [""])[0])
        elif action == "play":
            play(handle, params)
        elif action == "mark_watched":
            mark_watched(params)
        elif action == "tmdb_info":
            tmdb_info(params)
        elif action == "search":
            keyboard = xbmcgui.Dialog().input(get_string(30008, "Buscar"))
            if keyboard:
                show_listing(handle, "buscar",
                             urllib.parse.urlencode({"s": keyboard}), "1")
            else:
                xbmcplugin.endOfDirectory(handle)
        else:
            main_menu(handle)
    except urllib.error.URLError as exc:
        log("Erro de rede: %s" % (exc,))
        notify(get_string(30010, "Erro ao carregar o site. Verifique sua conexão."))
        try:
            xbmcplugin.endOfDirectory(handle)
        except Exception:
            pass
    except Exception as exc:  # não deixar o Kodi preso em uma tela vazia
        log("Erro inesperado: %r" % (exc,))
        notify(get_string(30010, "Erro ao carregar o site. Tente novamente."))
        try:
            xbmcplugin.endOfDirectory(handle)
        except Exception:
            pass


if __name__ == "__main__":
    router()
