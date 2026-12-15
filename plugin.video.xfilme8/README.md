# plugin.video.xfilme8

Addon de vídeo para Kodi (não oficial) que navega no catálogo de
<https://www.xfilme8.com/> e reproduz os torrents do site usando o
**Elementum** (`plugin.video.elementum`).

## Requisitos

- Kodi 19 (Matrix) ou superior — testado conceitualmente contra as APIs
  atuais (`xbmc.python` 3.0.0)
- **Elementum instalado e configurado** para reproduzir os torrents.
  Sem o Elementum o addon mostra o catálogo, mas avisa ao tentar reproduzir.

## Instalação

1. Gere/baixe o ZIP `plugin.video.xfilme8-1.0.0.zip` (a pasta
   `plugin.video.xfilme8/` já vai compactada dentro dele).
2. No Kodi: **Add-ons → Instalar a partir de arquivo ZIP** e selecione o arquivo.
3. Abra **Add-ons → Add-ons de vídeo → XFilmes**.

## Como funciona

- **Catálogo:** as páginas de listagem do site são lidas com a biblioteca
  padrão do Python (`urllib` + `re`) — nenhum módulo extra é necessário além
  dos fornecidos pelo Kodi. São suportados os caminhos do próprio site:
  lançamentos (`/` e `/page/N/`), categorias (`/categoria/<slug>/` e
  `/categoria/<slug>/page/N/` — filmes, séries, gêneros, 720p/1080p/4K,
  Top Filmes/Séries, 2026) e a busca (`/buscar/?s=<termo>`, página única).
- **Detalhes:** de cada título são extraídos pôster, sinopse, ano, gêneros,
  duração, nota IMDb, a ficha técnica do site e todas as fontes das seções
  de download (por tipo de áudio: Dual Áudio, Dublado Oficial, Legenda Fixa…).
- **Links de torrent:** diferente de outros sites, o XFilmes expõe os
  magnets **diretamente** nos botões da página de detalhes
  (`<a href="magnet:?xt=urn:btih:...">`) — não há redirecionador, token
  codificado nem página de anúncio para contornar. O addon lê o `href`
  dessas seções e monta o rótulo de cada fonte a partir do contexto:
  em filmes, o `<p>` de qualidade/tamanho que precede o botão
  (ex.: `WEB-DL 1080P [2.98 GB]`, incluindo a versão sem compactação e
  o 4K); em séries, o texto `EPISÓDIO 01 ao 02:` que precede cada botão,
  complementado pela qualidade do `dn` do magnet.
- **Reprodução:** o magnet é entregue ao Elementum com

  ```
  plugin://plugin.video.elementum/play?uri=<magnet url-encodado>
  ```

  Os itens de vídeo são marcados como *playable* no Kodi (`IsPlayable`),
  de modo que um clique sobre a qualidade/episódio reproduz imediatamente
  no Elementum — mesmo formato usado por outros addons que delegam a
  reprodução ao Elementum. Sem o Elementum, o clique apenas exibe um aviso.
  A reprodução passa pelo `play` do addon (que entrega a URL acima via
  `setResolvedUrl`) para que o fim do vídeo seja acompanhado e o item
  marcado como assistido automaticamente (ver abaixo).

## Assistidos

**Automático:** ao terminar de assistir — 90% ou mais do vídeo — o
filme/episódio é marcado como assistido sozinho e a lista é atualizada.
Sair no meio não marca. Abrir um episódio e sair imediatamente também não.

**Manual:** abra o menu de contexto de um filme, série ou episódio (botão direito do
mouse, clique longo no controle ou botão de informações) e escolha
**Marcar como assistido** (ou **Desmarcar como assistido**). O item passa a
exibir **[Visto]** no nome e `playcount=1` nas informações — o sinal que os temas
do Kodi usam para mostrar o tick de assistido sobre o pôster. A tela é
recarregada automaticamente após a marcação.

O estado fica salvo no perfil do addon
(`addon_data/plugin.video.xfilme8/watched.json`), portanto persiste
entre reinícios neste dispositivo/perfil do Kodi (não é gravado na
biblioteca de vídeo do Kodi). Marcar qualquer qualidade de um filme marca
o título; uma temporada só aparece marcada quando todos os episódios
estiverem marcados.

## Configuração

Em **Add-ons → XFilmes → Configurar** há um único ajuste:

- **URL do site** — padrão `https://www.xfilme8.com`. Ajuste se o site
  mudar de domínio.

## Aviso

Addon pessoal e não oficial, sem afiliação com o XFilmes, com o
Elementum ou com o projeto Kodi. Use apenas conteúdo ao qual você tenha
direito de acesso e respeite a legislação aplicável sobre direitos
autorais e redes P2P na sua região.

## Estrutura

```
plugin.video.xfilme8/
├── addon.xml
├── main.py            # roteador, scraping (stdlib) e integração com o Elementum
├── icon.png
├── fanart.jpg
└── resources/
    ├── settings.xml
    └── language/resource.language.pt_br/strings.po
```
