# -*- coding: utf-8 -*-
"""
Starck Filmes para Kodi (plugin.video.starckfilmes)

Addon de vídeo não oficial que navega no catálogo público de
https://starckfilmes-v35.com/ e reproduz os torrents por meio do
Elementum (plugin.video.elementum).

Como os links funcionam no site
--------------------------------
Cada botão de download da página de detalhes aponta para
``https://filmedl.com/?xid=<TOKEN>``. Esse token não precisa ser
seguido pelo navegador: ele é apenas o link magnet codificado em
Base64URL e embaralhado com a função ``unshuffleString`` usada pela
própria página de download (``r[e] = t[c]``, ``c = (c + 3) % len``).
Desfazendo o embaralhamento e decodificando o Base64URL obtemos
diretamente ``magnet:?xt=urn:btih:...``. É exatamente essa cadeia
que ``decode_xid()`` implementa abaixo — sem seguir redirecionadores
ou páginas de anúncio.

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
"""

import base64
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

ADDON_ID = "plugin.video.starckfilmes"
ELEMENTUM_ID = "plugin.video.elementum"
DEFAULT_BASE_URL = "https://starckfilmes-v36.com"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# Menus publicados pelo próprio site (valores dos parâmetros da URL).
GENRES = [
    ("Ação", "ação"),
    ("Animação", "animação"),
    ("Aventura", "aventura"),
    ("Biografia", "biografia"),
    ("Comédia", "comédia"),
    ("Crime", "crime"),
    ("Documentários", "documentário"),
    ("Drama", "drama"),
    ("Família", "família"),
    ("Fantasia", "fantasia"),
    ("Faroeste", "faroeste"),
    ("Ficção", "ficção"),
    ("Ficção-Científica", "ficção-científica"),
    ("Guerra", "guerra"),
    ("História", "história"),
    ("Mistério", "mistério"),
    ("Romance", "romance"),
    ("Suspense", "suspense"),
    ("Terror", "terror"),
]

AUDIO_TYPES = [
    ("Dual Áudio", "dual-áudio"),
    ("Dublado", "dublado"),
    ("Legendado", "legendado"),
    ("Nacional", "nacional"),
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
        xbmcgui.Dialog().notification("Starck Filmes", message, xbmcgui.NOTIFICATION_INFO, 5000)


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
# Decodificação do token xid -> magnet
# ---------------------------------------------------------------------------

def unshuffle(token):
    """Desfaz o embaralhamento da página de download do site.

    Algoritmo (o mesmo do JavaScript ``unshuffleString``): percorre a
    string original com passo +3 (pulando posições já usadas) e lê os
    caracteres do token nessa ordem.
    """
    size = len(token)
    used = [False] * size
    result = [""] * size
    index = 0
    for pos in range(size):
        while used[index]:
            index = (index + 1) % size
        used[index] = True
        result[pos] = token[index]
        index = (index + 3) % size
    return "".join(result)


def decode_xid(xid):
    """Converte o parâmetro ``xid`` de um botão do site no link magnet."""
    shuffled = xid.strip()
    if not shuffled:
        raise ValueError("xid vazio")
    encoded = unshuffle(shuffled)
    encoded += "=" * (-len(encoded) % 4)
    magnet = base64.urlsafe_b64decode(encoded.encode("ascii")).decode("utf-8", "ignore")
    if not magnet.startswith("magnet:?xt=urn:btih:"):
        raise ValueError("token decodificado não é um magnet: %r" % magnet[:60])
    return magnet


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


# ---------------------------------------------------------------------------
# Parsing do site
# ---------------------------------------------------------------------------

def _clean(text):
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _first(pattern, text, flags=0):
    match = re.search(pattern, text, flags)
    return match.group(1) if match else ""


def parse_listing(page_html):
    """Extrai os cards do catálogo de uma página de listagem.

    Estrutura de cada card no site::

        <div class="item"><div class="sub-item">
          <a href=".../catalog/SLUG/" title="Título">
            <div class="sl-p-imdb">6.0</div>
            <div class="post-image-sub" data-bk="POSTER"></div></a>
          <h3><a class="title" href="...">Título</a></h3>
          <div><span class="footer-year">2013</span>
               <span class="footer-audio-type">Dual Áudio</span></div>
    """
    items = []
    seen = set()
    for block in re.split(r'<div class="item">', page_html)[1:]:
        block = block[:6000]
        url = _first(r'<a href="([^"]+/catalog/[^"]+)"', block)
        if not url or url in seen:
            continue
        title = _clean(_first(r'<h3><a class="title"[^>]*>(.*?)</a>', block, re.S))
        if not title:
            title = _clean(_first(r'title="([^"]+)"', block))
        if not title:
            continue
        seen.add(url)
        items.append(
            {
                "title": title,
                "url": url,
                "poster": _first(r'data-bk="([^"]+)"', block),
                "rating": _first(r'class="sl-p-imdb">([^<]*)<', block),
                "year": _first(r'class="footer-year">([^<]*)<', block),
                "audio": _clean(_first(r'class="footer-audio-type">(.*?)</span>', block, re.S)),
            }
        )
    return items


def parse_detail(page_html, page_url=""):
    """Extrai metadados e fontes (botões de download) de uma página de detalhe."""
    title = _clean(_first(r'<meta property="og:title" content="([^"]+)"', page_html))
    title = re.sub(r"\s+Torrent\b.*$", "", title).strip()
    if not title:
        title = _clean(_first(r'<h2 class="post-title">(.*?)</h2>', page_html, re.S))
    if not title:
        title = re.sub(r"\s+Torrent\b.*$", "", _clean(_first(r"<h1>(.*?)</h1>", page_html, re.S)))

    info = {}
    poster = _first(r'<meta property="og:image" content="([^"]+)"', page_html)
    plot = _clean(
        _first(r'<div class="sinopse">\s*<span>Sinopse:</span>\s*<span>(.*?)</span>', page_html, re.S)
    )
    if not plot:
        plot = _clean(_first(r'<meta name="description" content="([^"]+)"', page_html))
        plot = re.sub(r"^\S+ Torrent\s*.{0,3}\s*(?:–|-|&[^;]+;)?\s*", "", plot)

    def field(label):
        return _clean(
            _first(re.escape(label) + r":\s*</span>\s*<span>(.*?)</span>", page_html, re.S)
        )

    genres = [g.strip() for g in field("Gênero").split(",") if g.strip()]
    rating = _first(r'class="sl-imdb"[^>]*>(?:<i[^>]*></i>)?\s*([\d.]+)\s*<', page_html)
    duration_text = field("Duração")
    duration = 0
    match = re.match(r"(?:(\d+)\s*h)?\s*(?:(\d+)\s*min)?", duration_text)
    if match and (match.group(1) or match.group(2)):
        duration = int(match.group(1) or 0) * 3600 + int(match.group(2) or 0) * 60

    extras = []
    for label in ("Formato", "Tamanho", "Idioma", "Legenda", "Qualidade de Video", "Qualidade do Audio"):
        value = field(label)
        if value:
            extras.append("%s: %s" % (label, value))
    if extras:
        plot = (plot + "\n\n" + " • ".join(extras)).strip()

    info = {
        "title": title,
        "url": page_url,
        "poster": poster,
        "plot": plot,
        "year": field("Lançamento") or _first(r"\((\d{4})\)", title),
        "genres": genres,
        "duration": duration,
        "rating": rating,
        "audio": field("Idioma"),
    }
    info["sources"] = _parse_sources(page_html)
    return info


def _parse_sources(page_html):
    """Coleta todos os botões ``filmedl.com/?xid=`` e decodifica os magnets."""
    sources = []
    seen = set()
    for match in re.finditer(r'href="https://filmedl\.com/\?xid=([^"\s]+)"', page_html):
        xid = match.group(1)
        try:
            magnet = decode_xid(xid)
        except Exception:
            continue
        if magnet in seen:
            continue
        seen.add(magnet)

        before = page_html[max(0, match.start() - 2500): match.start()]
        after = page_html[match.end(): match.end() + 1500]

        # Filme: o rótulo está no <span class="text"> logo após o link.
        movie_label = _clean(_first(r'<span class="text">(.*?)</span>\s*</span>', after, re.S))
        # Série: "EPISÓDIO NN:" antes do link, versão (<h3>) do bloco e
        # o texto do próprio link (ex.: "1080p"). A versão é o último
        # <h3> antes do link em toda a página (os blocos são sequenciais
        # e cada link de episódio é longo, então uma janela curta a perderia).
        episodes = re.findall(r"EPIS[ÓO]DIO\s*(\d+)", before, re.I)
        versions = re.findall(
            r"<h3>\s*<strong>(.*?)</strong>\s*</h3>", page_html[: match.start()], re.S | re.I
        )
        version = _clean(versions[-1]) if versions else ""
        version = re.sub(r"^VERSÃO\s*", "", version, flags=re.I)

        anchor_text = ""
        gt = after.find(">")
        if gt >= 0:
            end = after.find("</a>", gt)
            if end > gt:
                anchor_text = _clean(after[gt + 1: end])

        minfo = magnet_info(magnet)
        if movie_label:
            label = movie_label
        elif episodes:
            parts = ["Episódio %s" % episodes[-1].zfill(2)]
            if version:
                parts.append(version.title() if version.isupper() else version)
            if anchor_text:
                parts.append(anchor_text)
            label = " • ".join(parts)
        elif minfo["dn"]:
            label = minfo["dn"].replace(".", " ")
        else:
            label = anchor_text or "Torrent"
        # Só acrescenta o tamanho do magnet (xl) se o rótulo ainda não tiver um.
        if minfo["xl"] and not re.search(r"\d+(?:[.,]\d+)?\s*(?:GB|MB)\b", label):
            label = "%s (%s)" % (label, minfo["xl"])

        sources.append({"label": label, "magnet": magnet, "dn": minfo["dn"], "size": minfo["xl"]})
    return sources


def listing_url(query_string, page):
    """Monta a URL de uma listagem; a paginação do site é /page/N/?filtros."""
    base = get_base_url()
    if page and int(page) > 1:
        url = "%s/page/%d/" % (base, int(page))
    else:
        url = base + "/"
    if query_string:
        url += "?" + query_string
    return url


def has_next_page(page_html, page):
    """True se a paginação da página contém o link para a página seguinte."""
    nav = _first(r'class="pagenav">(.*?)</ul>', page_html, re.S)
    if nav:
        return ("/page/%d/" % (int(page) + 1)) in nav
    return False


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
    # Caminho legado: versões <= 1.0.4, em Kodi onde o xbmc.translatePath
    # antigo não resolvia para addon_data, gravavam watched.json dentro da
    # própria pasta do addon. Ele entra sempre como candidato de leitura
    # (mesclado e migrado para addon_data na primeira leitura); se a
    # atualização o tiver apagado, simplesmente não existirá mais ali.
    legacy = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watched.json")
    if legacy not in candidates:
        candidates.append(legacy)
    return candidates


def watched_path():
    """Caminho principal (escrita) do arquivo de assistidos."""
    return _watched_candidates()[0]


def magnet_hash(magnet):
    """Extrai o infohash (xt=urn:btih:...) de um magnet, em minúsculas."""
    match = re.search(r"xt=urn:btih:([A-Za-z0-9]+)", magnet or "")
    return match.group(1).lower() if match else (magnet or "")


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
        (get_string(30001, "Lançamentos"), "list", {"query": "", "page": "1"}),
        (get_string(30002, "Filmes"), "list", {"query": "type=filme", "page": "1"}),
        (get_string(30003, "Séries"), "list", {"query": "type=s%C3%A9rie", "page": "1"}),
        (get_string(30004, "Por Gênero"), "genres", {}),
        (get_string(30005, "Por Áudio"), "audio", {}),
        (get_string(30006, "Top IMDb"), "list", {"query": "topImdb=9.1", "page": "1"}),
        (get_string(30007, "Lançamentos 2026"), "list", {"query": "year=2026", "page": "1"}),
        (get_string(30008, "Buscar"), "search", {}),
    ]
    for label, action, params in entries:
        add_item(handle, label, action, folder=True, thumb=icon, **params)
    xbmcplugin.setContent(handle, "videos")
    xbmcplugin.endOfDirectory(handle)


def genre_menu(handle):
    for label, value in GENRES:
        add_item(handle, label, "list", folder=True, thumb=addon_icon(),
                 query=urllib.parse.urlencode({"genre": value}), page="1")
    xbmcplugin.setContent(handle, "videos")
    xbmcplugin.endOfDirectory(handle)


def audio_menu(handle):
    for label, value in AUDIO_TYPES:
        add_item(handle, label, "list", folder=True, thumb=addon_icon(),
                 query=urllib.parse.urlencode({"audioType": value}), page="1")
    xbmcplugin.setContent(handle, "videos")
    xbmcplugin.endOfDirectory(handle)


def show_listing(handle, query_string, page):
    page = int(page or 1)
    page_html = fetch_html(listing_url(query_string, page))
    items = parse_listing(page_html)
    if not items:
        notify(get_string(30010, "Nada encontrado nesta página."))
    params = urllib.parse.parse_qs(query_string or "")
    is_movie = params.get("type", [""])[0] == "filme"
    is_tv = params.get("type", [""])[0] == "série"
    xbmcplugin.setContent(handle, "movies" if is_movie else "tvshows" if is_tv else "videos")
    watched_keys = load_watched()

    for item in items:
        label = item["title"]
        suffix = []
        if item["year"]:
            suffix.append(item["year"])
        if item["audio"]:
            suffix.append(item["audio"])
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

    if has_next_page(page_html, page) or len(items) >= 32:
        add_item(handle, get_string(30009, "Próxima página »"), "list", folder=True,
                 thumb=addon_icon(), query=query_string, page=str(page + 1))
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

    xbmcplugin.setContent(handle, "videos")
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
    title = params.get("title", ["Starck Filmes"])[0]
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
            show_listing(handle, params.get("query", [""])[0], params.get("page", ["1"])[0])
        elif action == "genres":
            genre_menu(handle)
        elif action == "audio":
            audio_menu(handle)
        elif action == "detail":
            show_detail(handle, params.get("url", [""])[0])
        elif action == "play":
            play(handle, params)
        elif action == "mark_watched":
            mark_watched(params)
        elif action == "search":
            keyboard = xbmcgui.Dialog().input(get_string(30008, "Buscar"))
            if keyboard:
                show_listing(handle, urllib.parse.urlencode({"s": keyboard}), "1")
            else:
                xbmcplugin.endOfDirectory(handle)
        else:
            main_menu(handle)
    except urllib.error.URLError as exc:
        log("Erro de rede: %s" % exc)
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
