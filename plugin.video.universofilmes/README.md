# UniversoFilmes

Addon de vídeo para o **Kodi** que navega no catálogo do site
[Universo Torrent](https://universotorrent2.org) e reproduz filmes e séries
por **streaming torrent** usando o `plugin.video.elementum`.

## Pré-requisitos

- Kodi 19+ (Matrix) ou superior (testado no layout das APIs do Kodi 21/22)
- [Elementum](https://elementum.surge.sh/) instalado e configurado
  (`plugin.video.elementum`) — obrigatório para a reprodução

## Instalação

1. Baixe `plugin.video.universofilmes.zip`
2. No Kodi: **Add-ons → Instalar a partir de um ficheiro zip** (ícone de pacote no canto superior esquerdo)
3. Selecione o zip
4. Abra **Vídeos → Add-ons de vídeo → UniversoFilmes**

> O Kodi resolve automaticamente a dependência do Elementum indicada no
> `addon.xml`. Se o Elementum não estiver instalado, o add-on não será
> ativado.

## Funcionalidades

- **Filmes**, **Séries** e **Destaques** com capas TMDB, qualidade, nota IMDb
- **Lançamentos 2026**
- **19 gêneros** (Ação, Aventura, Comédia, Ficção científica, ...)
- **Anos** de 1941 a 2026
- **Buscar** por título (teclado na tela)
- Paginação em todas as listagens
- Página de detalhe com sinopse, diretor, gênero, ano, duração, qualidade,
  tamanho e **um item "Assistir" por link magnet** publicado no site
  (posts de série trazem um item por episódio + o pack da temporada)
- Metadados completos (poster/fanart via TMDB) para o skin do Kodi
- Item de **trailer do YouTube** quando o add-on do YouTube está instalado

## Como funciona

Os botões de download do site passam por um intersticial de anúncios, mas a
API REST pública do WordPress do próprio site
(`/wp-json/wp/v2/posts?slug=...`) expõe o conteúdo completo dos posts,
incluindo os links `magnet:?xt=urn:btih:...`. O UniversoFilmes lê magnets e
metadados por essa API (com fallback para o HTML da página) e entrega cada
magnet ao Elementum via URI de plug-in:

```
plugin://plugin.video.elementum/play?uri=<magnet>
```

O Elementum baixa os metadados do torrent, deixa você escolher o arquivo e
faz o streaming para o player do Kodi.

## Estrutura

```
plugin.video.universofilmes/
├── addon.xml      # metadados + dependencia do Elementum
├── main.py        # codigo do addon (somente stdlib + APIs do Kodi)
├── icon.png       # 512x512
├── fanart.jpg     # 1920x1080
└── README.md
```

## Aviso

Este add-on apenas navega em um site público e reproduz os links magnet que
ele publica, através do Elementum. Nenhum conteúdo é hospedado pelo add-on.
Use apenas conteúdo com direitos de distribuição. Licença: GPL-2.0-only.
