# afterZERO Cull — App nativo para macOS (sem PWA)

Guia para transformar o afterZERO (Triagem + Edição em lote) num **app nativo de Mac de verdade**: um `.app` independente, que abre pelo Dock, não depende da pasta do projeto, do `.venv`, do Homebrew nem de navegador, e não tem nada de PWA.

---

## Situação hoje (ponto de partida)

- `scripts/AfterZeroApp.swift` é uma janela Cocoa com **WKWebView** que carrega `http://127.0.0.1:8765`.
- O servidor Python é iniciado por um **LaunchAgent** (`~/Library/LaunchAgents/com.cerradolabs.afterzero.server.plist`). Ele aponta para `.venv/bin/python` **dentro da pasta do projeto**: se a pasta mudar de lugar, o app quebra.
- O **ExifTool** vem do Homebrew (`/opt/homebrew/bin/exiftool`), e o app não funciona num Mac sem ele.
- O frontend ainda é PWA: `manifest.json`, `sw.js` com cache, botão "Abrir no Navegador" e ícones de PWA.
- A pasta é escolhida digitando o caminho, e o app tem menus mínimos.

## Arquitetura alvo

```
afterZERO.app/
  Contents/
    MacOS/afterZERO                ← app Swift (AppKit + WKWebView), arm64
    Resources/
      python/                      ← Python 3.12 embutido (python-build-standalone, arm64)
      app/backend/ …               ← código Python do projeto
      app/frontend/ …              ← HTML/CSS/JS (sem manifest, sem sw.js)
      app/models/face_landmarker.task
      exiftool/                    ← Image-ExifTool (Perl) embutido
      AppIcon.icns
    Info.plist
```

- **O app Swift é o dono de tudo.** Ao abrir, ele inicia o servidor como **processo filho** (`Process`) com o Python embutido, numa porta local livre e com um token aleatório. Ao fechar, encerra o processo. **Nada de LaunchAgent.**
- A interface continua sendo o HTML/CSS/JS (com a skin Liquid Glass) dentro do WKWebView. O que é de sistema passa a ser **nativo**, por uma ponte JS ↔ Swift.
- Nenhuma dependência fora do `.app`: Python, bibliotecas, modelo MediaPipe e ExifTool vão todos dentro.

> **Por que não reescrever tudo em SwiftUI agora?** A análise (MediaPipe, OpenCV, rawpy, pHash) e a edição em lote estão em Python e testadas. Portar para Swift (Vision, Core Image, LibRaw) é um projeto à parte, de semanas. Este plano entrega um app nativo de verdade (instalação, janela, menus, Finder, Dock, notificações) mantendo o motor que já funciona. A reescrita em SwiftUI fica como **fase futura opcional**, no fim deste guia.

---

## Passo a passo

### Fase 1 — Projeto Xcode
1. Crie `native/afterZERO.xcodeproj` (App macOS, AppKit lifecycle, Swift, mínimo macOS 13, arquitetura arm64). Bundle id `com.cerradolabs.afterzero`, nome "afterZERO", versão 3.0.0.
2. Reaproveite o que presta de `scripts/AfterZeroApp.swift` (menus, janela, tela de carregamento), mas **remova toda a parte de `launchctl` e LaunchAgent**.
3. A tela de carregamento em HTML ganha a skin nova: fundo do tema, logo "*after*ZERO" e "Preparando análise…". Não use emoji.

### Fase 2 — Python embutido
1. Script `scripts/build_native.sh` que:
   - baixa o **python-build-standalone** (Astral), CPython 3.12, `aarch64-apple-darwin`, `install_only`, para `build/python/`;
   - instala as dependências de **runtime** nesse Python com `pip install --no-cache-dir -r requirements-runtime.txt`;
   - copia `backend/`, `frontend/`, `models/` e `app.py` para `Resources/app/`.
2. Crie `requirements-runtime.txt` **sem** o que não é usado em produção: `pytest`, `iniconfig`, `pluggy`, `matplotlib`, `sounddevice`, `Pygments`. Mantenha **só um** OpenCV: `opencv-contrib-python` **ou** `opencv-python-headless`, não os dois. Antes de cortar, confirme com `grep` no `backend/` que nada usa esses pacotes.
3. Limpe o Python embutido: remova `__pycache__`, `tests/` dos pacotes, `pip`, `ensurepip`, `idlelib`, `tkinter`. Pré-compile com `python -m compileall -q`.

### Fase 3 — ExifTool embutido
1. Baixe a distribuição **Image-ExifTool** (Perl puro, exiftool.org) para `Resources/exiftool/`.
2. Em `backend/config.py`, `find_exiftool()` procura **primeiro** em `os.environ["AFTERZERO_EXIFTOOL"]`, depois o caminho atual (Homebrew/PATH). O app Swift define essa variável apontando para `Resources/exiftool/exiftool`, executado com `/usr/bin/perl`.
3. Se o macOS um dia não tiver `/usr/bin/perl`, a tela de erro deve dizer isso claramente.

### Fase 4 — Servidor como processo filho
1. No Swift, ao abrir:
   - escolha uma porta livre (bind em `127.0.0.1:0`) e gere um token aleatório de 32 bytes;
   - inicie `Resources/python/bin/python3 Resources/app/app.py --host 127.0.0.1 --port <porta> --no-browser`, com o ambiente `AFTERZERO_TOKEN`, `AFTERZERO_EXIFTOOL`, `AFTERZERO_DATA_DIR=~/Library/Application Support/afterZERO`, `PYTHONDONTWRITEBYTECODE=1` e `PYTHONNOUSERSITE=1`;
   - mande stdout e stderr para `~/Library/Logs/afterZERO/server.log`;
   - aguarde `/api/health` (até 20 s) e só então carregue a interface.
2. No `app.py` e no `server.py`: aceite `--port`, `--no-browser` e a variável `AFTERZERO_DATA_DIR` (caches e previews vão para lá, não para a pasta do projeto). Adicione um middleware que exige o cabeçalho `X-AfterZero-Token` em `/api/*` quando `AFTERZERO_TOKEN` existir. O Swift injeta o token no frontend (veja a ponte) e o `fetch` do JS passa a enviá-lo.
3. Ao fechar (`applicationWillTerminate`), mande `SIGTERM` e, depois de 3 s, `SIGKILL`. Se o processo do servidor morrer com o app aberto, mostre uma tela de erro com o botão "Tentar de novo".
4. **Migração:** na primeira abertura, se existir o LaunchAgent antigo, rode `launchctl bootout gui/<uid>/com.cerradolabs.afterzero.server` e apague o `.plist`.

### Fase 5 — Ponte JS ↔ Swift (o que fica nativo)
Registre `WKScriptMessageHandlerWithReply` com o nome `afterzero`. No JS crie `frontend/native.js`:
```js
export const native = window.webkit?.messageHandlers?.afterzero
  ? (cmd, args = {}) => window.webkit.messageHandlers.afterzero.postMessage({ cmd, ...args })
  : null; // fora do app nativo (dev no navegador) os botões usam o comportamento atual
```
| Comando | O que o Swift faz | Onde usar no frontend |
|---|---|---|
| `pickFolder` | `NSOpenPanel` (só pastas) e devolve o caminho | `#btnPickFolder`, `#btnEditPickFolder`; o campo de texto vira só exibição |
| `revealInFinder {path}` | `NSWorkspace.activateFileViewerSelecting` | "Abrir no Finder" (`#btnEditOpenFinder`, `#btnEditReviewFinder`, `#btnNoAnchorFinder`) |
| `openLightroom {path, mode}` | abre o Lightroom Classic (`com.adobe.LightroomClassicCC7`) ou o Lightroom (`com.adobe.lightroomCC`) com a pasta | `#btnEditLaunchLr`, `#btnEditReviewLr`, `#btnNoAnchorLr` |
| `notify {title, body}` | `UNUserNotificationCenter`, só se a janela não estiver em foco | fim da análise, fim da movimentação, fim do lote |
| `progress {value}` | barra de progresso no ícone do Dock (`NSDockTile` com `NSProgressIndicator`) | durante análise e lote; `value: null` limpa |
| `badge {text}` | `NSApp.dockTile.badgeLabel` | número de destaques depois da triagem |
| `prefs.get / prefs.set {key, value}` | `UserDefaults` | tema (`az-theme`), pastas recentes, modo do Lightroom, checklist do guia: troque o `localStorage` por isso quando `native` existir |
| `token` | devolve o `AFTERZERO_TOKEN` | um `fetch` central passa a enviar `X-AfterZero-Token` |

**Arrastar pasta:** aceite pastas soltas na janela (registre o tipo `.fileURL` na janela/WKWebView) e no ícone do Dock (`application(_:open:)` mais `CFBundleDocumentTypes` com `public.folder` no Info.plist). Nos dois casos, chame a função JS que inicia a análise com aquele caminho.

### Fase 6 — Menus e janela nativos
- **Menus:**
  - **afterZERO:** Sobre, Ajustes… (⌘,), Ocultar, Encerrar.
  - **Arquivo:** Abrir pasta… (⌘O), Abrir recente (lista nativa), Mostrar no Finder (⌘⇧R), Desfazer movimentação.
  - **Editar:** o padrão.
  - **Ver:** Triagem (⌘1), Edição em lote (⌘2), Tema Branco ou Preto (⌘⇧T), Tamanho das miniaturas +/− (⌘+ / ⌘−), Tela cheia.
  - **Janela:** o padrão.
  - **Ajuda:** Guia rápido (abre o `#btnQuickGuide`) e Mostrar log.
  
  Remova "Abrir no Navegador" e "Recarregar".
- **Janela:** `titlebarAppearsTransparent = true`, `.fullSizeContentView`, sem título visível, para o vidro da skin ir até o topo. Os botões de semáforo ficam por cima da barra do app: deixe 80 px livres à esquerda do `#topbar` quando estiver no app nativo (classe `is-native` no `<html>`).
- A janela lembra posição e tamanho (`setFrameAutosaveName`). O tamanho mínimo é 1100×700.
- Desligue o menu de contexto padrão do WebKit ("Recarregar", "Inspecionar") nas builds de release. Deixe-o ligado nas de debug.
- `NSApp.appearance` segue o tema da skin (Preto = `.darkAqua`, Branco = `.aqua`), avisado pela ponte em `prefs.set az-theme`.

### Fase 7 — Remover o PWA
- **Arquivos:** apague `frontend/manifest.json`, `frontend/sw.js` e o `<link rel="manifest">`, e remova qualquer `navigator.serviceWorker.register(...)`.
- **Desregistro:** adicione uma vez no início: `navigator.serviceWorker?.getRegistrations().then(rs => rs.forEach(r => r.unregister()))`, para limpar instalações antigas.
- **Ícones de PWA:** remova `frontend/icons/` do HTML; o ícone do app é só o `.icns`. Ajuste `scripts/generate_icons.py` para gerar só o `.icns`.
- **Textos:** README e Guia rápido não falam mais em "instalar pelo navegador".
- **Modo dev:** o modo navegador (`./run.sh`) continua existindo só para desenvolvimento.

### Fase 8 — Build, assinatura e instalação
- `scripts/build_native.sh` faz tudo:
  1. prepara o Python e as dependências (Fase 2) e o ExifTool (Fase 3);
  2. roda `xcodebuild -project native/afterZERO.xcodeproj -scheme afterZERO -configuration Release`;
  3. copia os Resources;
  4. assina: `codesign --force --deep --sign -` (ad-hoc; assina antes cada `.so`/`.dylib` do Python);
  5. gera `dist/afterZERO-3.0.0.dmg` com `hdiutil` (janela com atalho para Aplicativos);
  6. opcional: `--install` copia para `/Applications`.
- Se um dia tiver conta Apple Developer: troque o ad-hoc por "Developer ID Application", use hardened runtime com a entitlement `com.apple.security.cs.disable-library-validation` (necessária para o Python embutido) e `notarytool`.
- Deixe a build antiga (`scripts/build_mac_app.py`) como `legacy`, ou apague depois que a nova estiver aprovada.

### Fase 9 — Testes
- `pytest` continua passando (rode no `.venv` de dev **e** com o Python embutido: `Resources/python/bin/python3 -m pytest tests`, com o pytest instalado só para esse teste).
- Teste manual numa conta nova do macOS, **sem Homebrew e sem a pasta do projeto**: abrir, escolher pasta pelo painel nativo, analisar, mover destaques, desfazer, editar em lote e abrir no Lightroom.

---

## Critérios de aceite

- [ ] `afterZERO.app` abre pelo Dock ou Spotlight e funciona mesmo depois de **mover ou apagar a pasta do projeto** e **desinstalar o ExifTool do Homebrew**.
- [ ] Nenhum LaunchAgent: `launchctl list | grep afterzero` vazio. Ao fechar o app, nenhum processo Python fica rodando.
- [ ] Nada de PWA: sem `manifest`, sem service worker e sem "Abrir no navegador".
- [ ] Pasta escolhida por painel nativo, arrastando para a janela e arrastando para o ícone do Dock.
- [ ] Finder e Lightroom abrem pelo app; há notificação ao terminar análise e lote; o Dock mostra o progresso.
- [ ] Menus com ⌘O, ⌘1, ⌘2, ⌘⇧T e ⌘, funcionando; a janela lembra tamanho e posição.
- [ ] O tema e as pastas recentes ficam salvos entre aberturas (UserDefaults).
- [ ] A API só responde com o token: `curl` sem o cabeçalho recebe 401.
- [ ] Logs em `~/Library/Logs/afterZERO/server.log`.
- [ ] DMG gerado em `dist/`, com o tamanho do app informado no fim da build.
- [ ] `pytest` passando.

---

## Fase futura (opcional): interface 100% SwiftUI

Depois do app nativo estável, dá para trocar o WKWebView por SwiftUI aos poucos:
- **Primeiro:** só a Triagem, usando a mesma API local (o Python continua como motor). `LazyVGrid` para as rajadas e `.ultraThinMaterial` / `glassEffect` (macOS 26) para o vidro.
- **Depois, se valer a pena:** o motor também. Vision (`VNDetectFaceLandmarksRequest`) para olhos, Core Image/Metal para nitidez, LibRaw ou Core Image RAW para previews e pHash em Swift. Isso elimina o Python embutido e reduz bastante o tamanho do app.
