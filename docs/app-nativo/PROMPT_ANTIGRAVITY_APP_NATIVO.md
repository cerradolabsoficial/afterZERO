Cole o texto abaixo no Antigravity, dentro do projeto afterZERO (Cull):

---

Quero transformar o afterZERO (Triagem + Edição em lote) num app nativo de macOS de verdade, e não um PWA.

Leia `docs/app-nativo/NATIVE_APP_GUIDE.md` e siga as fases dele na ordem. Resumo do que muda:
- Projeto Xcode novo em `native/` (AppKit + WKWebView, arm64, macOS 13+), reaproveitando o que presta de `scripts/AfterZeroApp.swift`, **sem LaunchAgent**.
- Python 3.12 embutido no `.app` (python-build-standalone) com só as dependências de runtime, mais o modelo MediaPipe e o ExifTool (Perl) embutidos. O app não pode depender da pasta do projeto, do `.venv` nem do Homebrew.
- O app Swift inicia o servidor como processo filho, em porta livre e com token, e o encerra ao fechar.
- Ponte JS ↔ Swift para escolher pasta (NSOpenPanel), arrastar pasta para a janela e para o Dock, abrir no Finder, abrir o Lightroom, notificações, progresso no Dock e preferências em UserDefaults.
- Menus nativos completos e janela com barra de título transparente (para a skin Liquid Glass ir até o topo).
- Remover tudo de PWA: `manifest.json`, `sw.js`, registro de service worker, "Abrir no navegador" e ícones de PWA.
- `scripts/build_native.sh` que gera o app assinado (ad-hoc) e um DMG em `dist/`.

Regras:
1. Não mude a lógica de análise, agrupamento, movimentação de arquivos nem a edição em lote/`.xmp`. Só o empacotamento, a ponte nativa e o mínimo de backend que o guia pede (`--port`, `--no-browser`, `AFTERZERO_DATA_DIR`, token, `AFTERZERO_EXIFTOOL`).
2. Não renomeie ids, data-attributes ou classes que o JS usa.
3. O modo navegador (`./run.sh`) continua funcionando só para desenvolvimento: no navegador, os botões caem no comportamento atual quando a ponte nativa não existe.
4. Se a skin Liquid Glass (`design/skin-liquid-glass/`) ainda estiver em andamento, termine ela antes, ou mantenha as duas tarefas em commits separados.

Trabalhe por fases e me mostre o resultado de cada uma. No fim, rode o `pytest`, gere o DMG, me diga o tamanho do app e confira a lista "Critérios de aceite" item por item. Se quiser, faça também o teste numa conta nova do macOS sem Homebrew e sem a pasta do projeto, descrito na Fase 9.
