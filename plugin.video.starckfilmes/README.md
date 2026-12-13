# plugin.video.starckfilmes

Addon de vídeo para Kodi (não oficial) que navega no catálogo de
<https://starckfilmes-v35.com/> e reproduz os torrents do site usando o
**Elementum** (`plugin.video.elementum`).

## Requisitos

- Kodi 19 (Matrix) ou superior — testado conceitualmente contra as APIs
  atuais (`xbmc.python` 3.0.0)
- **Elementum instalado e configurado** para reproduzir os torrents.
  Sem o Elementum o addon mostra o catálogo, mas avisa ao tentar reproduzir.

## Instalação

1. Gere/baixe o ZIP `plugin.video.starckfilmes-1.0.6.zip` (a pasta
   `plugin.video.starckfilmes/` já vai compactada dentro dele).
2. No Kodi: **Add-ons → Instalar a partir de arquivo ZIP** e selecione o arquivo.
3. Abra **Add-ons → Add-ons de vídeo → Starck Filmes**.

## Como funciona

- **Catálogo:** as páginas de listagem do site são lidas com a biblioteca
  padrão do Python (`urllib` + `re`) — nenhum módulo extra é necessário além
  dos fornecidos pelo Kodi. São suportados os filtros do próprio site
  (`?type=filme`, `?type=série`, `?genre=...`, `?audioType=...`,
  `?topImdb=9.1`, `?year=2026`, `?s=busca`) e a paginação `/page/N/?filtros`.
- **Detalhes:** de cada título são extraídos pôster, sinopse, ano, gêneros,
  duração, nota e todos os botões de download. Em séries, cada episódio vira
  um item separado (ex.: `Episódio 01 • Dual Áudio • 1080p`).
- **Links de torrent:** no site, cada botão aponta para
  `https://filmedl.com/?xid=<TOKEN>`. Esse token é o link magnet apenas
  **embaralhado + Base64URL** (é o que a própria página de download do
  redirecionador desfaz com `unshuffleString`/`decodeBase64Url` antes de
  mostrar o botão "Copiar Magnet"). O addon desfaz a codificação
  localmente — sem seguir redirecionadores, contadores ou páginas de anúncio.
- **Reprodução:** o magnet decodificado é entregue ao Elementum com

  ```
  plugin://plugin.video.elementum/play?uri=<magnet url-encodado>
  ```

  Os itens de vídeo são marcados como *playable* no Kodi (`IsPlayable`),
  de modo que um clique sobre o título/qualidade reproduz imediatamente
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
(`addon_data/plugin.video.starckfilmes/watched.json`), portanto persiste
entre reinícios neste dispositivo/perfil do Kodi (não é gravado na
biblioteca de vídeo do Kodi). Marcar qualquer qualidade de um filme marca
o título; uma temporada só aparece marcada quando todos os episódios
estiverem marcados.

## Configuração

Em **Add-ons → Starck Filmes → Configurar** há um único ajuste:

- **URL do site** — padrão `https://starckfilmes-v35.com`. Ajuste se o site
  mudar de domínio (ex.: `v36`).

## Aviso

Addon pessoal e não oficial, sem afiliação com o Starck Filmes, com o
Elementum ou com o projeto Kodi. Use apenas conteúdo ao qual você tenha
direito de acesso e respeite a legislação aplicável sobre direitos
autorais e redes P2P na sua região.

## Estrutura

```
plugin.video.starckfilmes/
├── addon.xml
├── main.py            # roteador, scraping (stdlib) e integração com o Elementum
├── icon.png
├── fanart.jpg
└── resources/
    ├── settings.xml
    └── language/resource.language.pt_br/strings.po
```
