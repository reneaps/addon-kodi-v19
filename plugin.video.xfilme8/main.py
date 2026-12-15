# -*- coding: utf-8 -*-
"""
XFilmes para Kodi (plugin.video.xfilme8)

Addon de vídeo não oficial que navega no catálogo público de
https://www.xfilme8.com/ e reproduz os torrents do site por meio do
Elementum (plugin.video.elementum).

Como os links funcionam no site
--------------------------------
As páginas de detalhe expõem os links de torrent **diretamente** como
``<a href="magnet:?xt=urn:btih:...">`` dentro de seções de download
por tipo de áudio (``xbr-model-download-card``, ex.: "DUAL ÁUDIO",
"DUBLADO OFICIAL"). Não há redirecionador nem token codificado: basta
ler o href do magnet.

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

Estrutura do site (URLs)
------------------------
- Lançamentos: ``/`` e ``/page/N/``
- Categorias: ``/categoria/<slug>/`` e ``/categoria/<slug>/page/N/``
  (filmes, series-hd, gêneros, 720p/1080p/4k, top-filmes-hd, 2026...)
- Busca: ``/buscar/?s=<termo>`` (página única, sem paginação)
- Detalhe: ``/<slug-do-titulo>/``
"""

import gzip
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


def elementum_play_url(magnet):
    """URL pública do Elementum para reproduzir um magnet."""
    return "plugin://%s/play?uri=%s" % (ELEMENTUM_ID, urllib.parse.quote(magnet, safe=""))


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


def _parse_sources(page_html):
    """Coleta os magnets das seções de download e monta o rótulo de cada fonte."""
    sources = []
    seen = set()

    def build_label(head, p_label, episode, quality, xl, dn):
        parts = []

        def add(part):
            if part and part.lower() not in [p.lower() for p in parts]:
                parts.append(part)

        if episode:
            add(episode)
        if head:
            add(head.title())
        if p_label:
            add(p_label)
        elif quality:
            add(quality)
        elif not episode:
            add(_dn_episode(dn))
        label = " • ".join(parts)
        if xl and not re.search(r"\d+(?:[.,]\d+)?\s*(?:GB|MB)\b", label):
            label = "%s (%s)" % (label, xl) if label else xl
        return label or "Torrent"

    sections = re.findall(
        r'<section class="xbr-model-download-card[^>]*>(.*?)</section>', page_html, re.S)
    if not sections:
        # Layout inesperado: usa todos os magnets da página com rótulo do dn.
        sections = [page_html]

    for sec in sections:
        head = _clean(_first(r"<h2[^>]*>(.*?)</h2>", sec, re.S))
        anchors = list(re.finditer(
            r'href="(magnet:[^"]+)"[^>]*>(.*?)</a>', sec, re.S))
        for anchor in anchors:
            magnet = anchor.group(1)
            if magnet in seen:
                continue
            seen.add(magnet)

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

            minfo = magnet_info(magnet)
            dn = minfo["dn"]
            if not episode and not p_label:
                episode = _dn_episode(dn)
            # Qualidade: botão (séries) ou dn; filmes já têm no p_label.
            button = _clean(anchor.group(2))
            if "MAGNET" in button.upper() or len(button) > 12:
                button = ""
            quality = (button or _dn_quality(dn)).upper()

            sources.append({
                "label": build_label(head, p_label, episode, quality, minfo["xl"], dn),
                "magnet": magnet,
                "dn": dn,
                "size": minfo["xl"],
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

    sources = _parse_sources(page_html)
    visible = re.sub(r"<script.*?</script>", " ", page_html, flags=re.S | re.I)
    og_description = _clean(_first(
        r'<meta property="og:description" content="([^"]+)"', page_html))
    is_series = bool(
        "INFORMAÇÕES DA SÉRIE" in visible
        or og_description.startswith("Série:")
        or any(re.search(r"\bS\d{1,2}E\d{1,3}\b", s["dn"], re.I) for s in sources)
        or re.search(r"-\d+-temporada/?$", urllib.parse.urlparse(page_url).path or "", re.I)
    )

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
        return magnet_hash(source["magnet"]) in watched or source["magnet"] in watched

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


def make_list_item(label, path_url="", thumb="", fanart="", info=None, is_playable=False,
                   context_items=None):
    item = xbmcgui.ListItem(label=label, path=path_url)
    art = {}
    if thumb:
        art["thumb"] = thumb
    elif addon_icon():
        art["thumb"] = addon_icon()
    if fanart:
        art["fanart"] = fanart
    if art:
        item.setArt(art)
    if is_playable:
        item.setProperty("IsPlayable", "true")
    if info:
        item.setInfo("Video", info)
    if context_items:
        try:
            item.addContextMenuItems(context_items)
        except Exception:
            pass
    return item


def add_item(handle, label, action, folder=True, thumb="", fanart="", info=None,
             item_url=None, watched_key="", watched_url="", watched_kind="", **params):
    # item_url permite apontar o item direto para outro addon (ex.: a URL
    # plugin:// do Elementum); sem ela, usa a URL deste addon com os params.
    url = item_url or build_url(sys.argv[0], action=action, **params)
    watched = is_watched(watched_key) if watched_key else False
    # Itens que não são pastas PRECISAM da propriedade IsPlayable: sem ela o
    # Kodi trata o clique como navegação de pasta e ignora o item (o vídeo só
    # toca pelo "Reproduzir" do menu de contexto).
    context_items = None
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
        context_items = [(ctx_label, "RunPlugin(%s)" % ctx_url)]
        if watched:
            # Nada de "✓" (U+2713) no rótulo: a fonte de vários temas não tem
            # esse glifo e o Kodi mostra um retângulo. Texto puro funciona em
            # qualquer tema; o tick gráfico continua vindo do playcount=1.
            label = "[Visto] " + label
    item = make_list_item(label, url, thumb, fanart, info,
                          is_playable=not folder, context_items=context_items)
    xbmcplugin.addDirectoryItem(handle, url, item, isFolder=folder)
    return item


def video_info(item, title="", plot="", year="", genres=None, duration=0, rating="", poster="",
               watched=False):
    info = {"title": title or item["title"]}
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
    return info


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
        info = video_info(item, title=item["title"], year=item["year"], rating=item["rating"],
                          watched=watched)
        add_item(handle, label, "detail", folder=True, thumb=item["poster"],
                 fanart=item["poster"], info=info, url=item["url"],
                 watched_key=item["url"], watched_kind="title")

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
        source_hash = magnet_hash(source["magnet"])
        watched = source_hash in watched_keys or source["magnet"] in watched_keys
        info = video_info(
            detail,
            title=detail["title"],
            plot=detail["plot"],
            year=detail["year"],
            genres=detail["genres"],
            duration=detail["duration"],
            rating=detail["rating"],
            watched=watched,
        )
        add_item(
            handle,
            source["label"],
            "play",
            folder=False,
            thumb=detail["poster"],
            fanart=detail["poster"],
            info=info,
            magnet=source["magnet"],
            title=detail["title"],
            poster=detail["poster"],
            key=source_hash,
            url=url,
            refresh=current_dir_url(),
            watched_key=source_hash,
            watched_url=url,
            watched_kind="source",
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
    resolved.setInfo("Video", {"title": title})
    xbmcplugin.setResolvedUrl(handle, True, resolved)
    # O Kodi passa a reproduzir (via Elementum) enquanto este script
    # continua rodando: é aqui que marcamos como assistido ao terminar.
    _wait_and_mark_watched(magnet, params)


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
