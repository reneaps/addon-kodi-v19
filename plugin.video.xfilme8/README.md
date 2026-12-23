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

1. Gere/baixe o ZIP `plugin.video.xfilme8-1.0.4.zip` (a pasta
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
- **Links de torrent:** os botões da página de detalhes aparecem em dois
  formatos. Alguns posts trazem o magnet **direto**
  (`<a href="magnet:?xt=urn:btih:...">`); outros — hoje praticamente
  todos — trazem o link **codificado** `?go=p2.<token>`, cujo token muda
  a cada carregamento da página. Nesses casos o addon segue a cadeia
  HTTP do próprio site (com cookies de sessão): `?go=` → `receitas.php`
  → (redirect JS) → `subsnew.php`, página que contém o magnet completo,
  e usa esse magnet dali em diante (inclusive como chave estável dos
  "assistidos"). O addon lê os `href` dessas seções e monta o rótulo de
  cada fonte a partir do contexto:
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

## Informações (TMDB)

Todos os itens de filme, série/temporada e episódio carregam a tag de
metadados completa do Kodi (`mediatype`, título, ano, sinopse, gêneros,
duração, nota, arte pôster/fanart e — nas páginas de detalhe — **IMDb
ID**, título original, trailer do YouTube e temporada/episódio). Com
isso, a opção **Informações** do menu de contexto do Kodi abre o
diálogo de informações do vídeo preenchido e com o botão
**Atualizar/Refresh** ativo, executado pelo scraper associado ao
conteúdo: **The Movie Database Python**
(`metadata.themoviedb.org.python`, filmes) e
`metadata.tvshows.themoviedb.org.python` (séries/episódios) — o IMDb
ID da tag casa o título exato no TMDB, dispensando busca por nome.

Além disso, todo link de filme/série/episódio ganhou o item de contexto
**Informações (TMDB)**, que baixa a página de detalhe, monta a tag
completa daquele título/fonte (para episódios, com temporada e número
do episódio extraídos do rótulo/`dn` do torrent) e abre o mesmo
diálogo via `Dialog().info()`. Os scrapers são dependências
**opcionais**: sem eles, o diálogo mostra os dados do próprio site.

O quadro **Elenco** é preenchido com os créditos do TMDB (atores,
personagens, ordem e foto), buscados na API oficial por IMDb ID exato
— com busca por título/ano como reserva; episódios usam os créditos
do próprio episódio, com fallback para o elenco principal da série.
Isso vale para os itens da página de detalhe (Informações embutida) e
para o item **Informações (TMDB)**; nas listagens, o elenco é buscado
sob demanda ao abrir esse item (sem uma chamada por card). A chave da
API usada é a configurada em *Configurar → Chave API do TMDB
(opcional)*; sem configuração, são usadas as chaves públicas embutidas
nos scrapers do Team Kodi. Qualquer falha da API abre o diálogo
normalmente, apenas sem o quadro de elenco.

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

Em **Add-ons → XFilmes → Configurar**:

- **URL do site** — padrão `https://www.xfilme8.com`. Ajuste se o site
  mudar de domínio.
- **Chave API do TMDB (opcional)** — sua chave pessoal da API do TMDB
  para buscar o elenco. Vazio usa as chaves públicas dos scrapers do
  Team Kodi.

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
