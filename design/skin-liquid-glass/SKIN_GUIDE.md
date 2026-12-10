# afterZERO Cull — Skin Liquid Glass (Branco / Preto)

Guia de implementação para adotar no **afterZERO Cull** (triagem + edição em lote) a mesma skin do afterZERO Edits. Foi escrito para um agente de código (Antigravity) seguir passo a passo.

**Referência visual (canvas interativo, página "afterZERO Cull"):** https://claude.ai/artifact/PqRHAzX1FPXULWAznvJVzR
As telas, nos dois temas: Início → Analisando → Triagem → Concluído → Edição em lote.
Os arquivos `design-source/*.dc.html` são o código-fonte dessas telas. Use-os como especificação visual (medidas, cores, hierarquia), não para rodar no app: eles dependem do runtime do canvas.

---

## O que tem nesta pasta

| Arquivo | Para quê |
|---|---|
| `tokens.json` | Fonte da verdade: cores dos temas Branco e Preto, tipografia, raios, tamanhos e efeitos. Iguais aos do Edits. |
| `afterzero-cull-skin.css` | Camada de CSS pronta. Sobrescreve as classes atuais do Cull (`.btn`, `.filter-tab`, `.photo-card`, `.burst-group`, `.check-card`, `.step-pill` etc.) e define as variáveis dos dois temas. |
| `skin.js` | Tema salvo no `localStorage` (mesma chave `az-theme` do Edits, então os dois apps ficam no mesmo tema) e luz ambiente a partir da foto em foco. Expõe `window.azSkin`. |
| `design-source/` | `CullInicio`, `CullProgresso`, `CullTriagem`, `CullConcluido`, `CullLote` (tema Branco), as versões `…Preto` e o `canvas.json`. |
| `PROMPT_ANTIGRAVITY.md` | Prompt pronto para colar no Antigravity. |

---

## Regras que não podem ser quebradas

1. **Não renomear nem remover nenhum `id`, `data-*` ou classe usada pelo JS** (`app.js` e `batch_edit.js`). Exemplos: `#scanForm`, `#btnStartScan`, `#btnMoveHighlights`, `#btnMoveCount`, `.mode-tab[data-mode]`, `.filter-tab[data-filter]`, `.seg-btn[data-view]`, `.photo-card[data-photo-id]`, `.star-toggle-btn`, `.is-highlight`, `.is-rejected`, `.is-focused`, `#editStepper .step-pill[data-step]`, os `#opt…` dos checkboxes e `#btnEditApplyMain`. **Pode mover elementos e acrescentar classes.**
2. **O app é offline e tem PWA.** Não carregar nada de CDN. As fontes caem em SF Pro e New York, que já vêm no macOS. Se quiser Geist e Instrument Serif iguais ao canvas, baixe os `.woff2` (licença OFL) para `frontend/fonts/` e declare `@font-face` locais.
3. **Service worker:** em `frontend/sw.js`, suba `CACHE_NAME` para `"afterzero-shell-v3"` e acrescente `/static/skin/afterzero-cull-skin.css` e `/static/skin/skin.js` em `SHELL_ASSETS`. Sem isso, o app instalado continua mostrando a interface antiga.
4. **Lógica intocada:** pipeline, grouper, analyzer, file_ops, batch_editor, `undo_log.json` e `edit_undo_log.json`. Esta tarefa é só de interface.
5. **Atalhos iguais:** Espaço marca/desmarca, Enter dá zoom, setas navegam.

---

## Passo a passo

### 1. Copiar os arquivos
- `afterzero-cull-skin.css` → `frontend/skin/afterzero-cull-skin.css`
- `skin.js` → `frontend/skin/skin.js`

O FastAPI já serve `frontend/` em `/static`.

### 2. `index.html`: cabeça e scripts
```html
<html lang="pt-BR" data-theme="preto">
...
<link rel="stylesheet" href="/static/styles.css" />
<link rel="stylesheet" href="/static/batch_edit.css" />
<link rel="stylesheet" href="/static/skin/afterzero-cull-skin.css" />   <!-- por último -->
...
<script src="/static/skin/skin.js"></script>   <!-- antes do app.js -->
<script src="/static/app.js"></script>
<script src="/static/batch_edit.js"></script>
```

### 3. Barra superior (`#topbar`) — todas as telas
- **Logo:** `<span class="brand-name">after<strong>ZERO</strong></span>`, seguido de um rótulo pequeno "CULL" (12 px, 700, espaçamento .12em, cor `--mu`). Remova `.brand-mark` (★) e `.brand-tag`.
- **Esquerda:** `#activeFolderPill` vira pílula de vidro com ícone SVG de pasta, nome da pasta e, em cinza, "· N RAW".
- **Centro:** as `.mode-tab` dentro de um contêiner `.mode-tabs`, com um número antes de cada uma ("1 Triagem", "2 Edição em lote").
- **Direita:**
  - **Na triagem:** `#highlightCounter` como pílula de vidro (estrela + número em negrito + "de 1.284" em cinza), `#btnUndoMove` como botão só de ícone e `#btnMoveHighlights` como `btn-primary` com o texto "Mover N destaques →".
  - **Na edição em lote:** `#editStatusPill` mostrando "4 âncoras | 202 alvos" e "Abrir Lightroom".
  - **Novo botão `#btnTheme`** (ícone de sol/lua, só ícone, 44×44) e `#btnQuickGuide` como pílula "Guia rápido".

### 4. Tela Início (`#setupSection`)
- `.setup-card` centralizado, 760 px, raio 36. Título "Nova triagem" em serif 52 px e texto curto em cinza (veja `CullInicio.dc.html`).
- **Nova área de arrastar e soltar** acima do campo de caminho: tracejado, com uma pérola de ícone de upload e o texto "Arraste a pasta de RAWs aqui". Ligue o `drop` ao mesmo fluxo do `#rootDirInput`.
- `.input-row`: `#rootDirInput` (pílula de 52 px) + `#btnPickFolder` ("Escolher pasta", ícone SVG). O botão `#btnStartScan` sai dessa linha e desce para o rodapé do cartão, à direita, como `btn-primary btn-lg` "Analisar pasta →". À esquerda dele vai a contagem de RAW encontrados, se o backend já souber.
- **Pastas recentes** como pílulas pequenas, se houver histórico.
- `details.advanced-settings` aberto por padrão, com os 4 parâmetros em grade de 4 colunas: Rajada (s), Similaridade, Olho fechado e Nitidez mín. Os `input[type=number]` ganham botões − e + ao redor; o CSS já arredonda.
- `#systemStatus` sai do cartão e vira a pílula "ExifTool e MediaPipe prontos" no canto direito do topo, com `.status-dot`.

### 5. Tela Analisando (`#progressSection`)
- `.progress-card`, 860 px. À esquerda, **anel de progresso** de 260 px: SVG com dois `circle` (trilho e preenchimento com `stroke-dasharray`), o percentual em serif 72 px no centro e "N de 1.284" abaixo. Mantenha `#progressBarFill` e `#progressPercent` atualizados; o anel pode ler o mesmo valor.
- À direita: título "Analisando", `#progressMessage` e **lista das etapas do pipeline** (Extrair previews, Agrupar rajadas, Rostos e olhos, Nitidez, Pré-seleção). A etapa atual fica como pílula sólida e as concluídas com ✓. Use as mensagens que o backend já manda para saber a etapa.
- Rodapé: `#progressElapsed` e um botão "Cancelar", se o backend permitir.

### 6. Tela Triagem (`#gallerySection`) — a principal
- Layout em duas colunas: **galeria** (flex 1) + **novo `<aside id="inspector">`** (388 px) à direita.
- `#reviewToolbar`: `.filter-tabs` (adicione o filtro **"Olho fechado"**, usando os badges de olho já calculados), `.segmented` Rajadas/Grade, o tamanho de miniatura (`#thumbSizeSlider` com trilho de vidro e pérola) e `#btnResetAuto` como botão só de ícone.
- `.burst-group` vira cartão de vidro: título "Rajada N" em serif 26 px, meta em cinza ("6 fotos · 16:42:08") e um botão novo **"Manter só a melhor"**. Ele marca como destaque só a melhor nitidez da rajada, sem olho fechado, e desmarca as outras.
- `.photo-card`: a skin já cuida da pérola de estrela, foco com elevação, rejeitada apagada e selos de vidro. Adicione um selo **"MELHOR"** na foto de melhor nota da rajada.
- **`#inspector` (novo)** mostra a foto em foco (`state.focusedPhotoId`):
  - título "Inspecionar" (`.az-panel-title`) e, à direita, "3 de 6 · Rajada 14";
  - preview grande 3:2 com o nome do arquivo num selo de vidro, e o EXIF numa linha (ISO, mm, ƒ, s, hora);
  - `.az-analysis` com linhas `.az-analysis-row`: **Nitidez** (barra `.az-meter` + número), **Olhos** ("2 rostos · abertos" ou "Fechado em 1 rosto", com classe `warn`), **Exposição** e **Na rajada** ("Melhor de 6" ou "3ª de 6");
  - botões grandes: **Destacar** (Espaço) / **Rejeitar** (X) e **Zoom 100%** (Enter, abre o lightbox atual) / **Comparar** (C, opcional);
  - rodapé: ‹ e **"Próxima rajada ›"**.
  
  Clicar num card passa a **focar** a foto (atualiza o inspetor). O zoom vai para Enter, duplo clique ou o botão Zoom.

### 7. Tela Concluído (`#completeSection`)
- `.complete-card` centralizado. No lugar de `.complete-icon`, uma pérola com ✓ em SVG. Título "Triagem concluída" em serif 52 px.
- `#completeSummary` e `#completeDetails` viram **4 blocos de número**: fotos analisadas, rajadas agrupadas, destaques movidos e olhos fechados (número em serif 46 px, rótulo em cinza).
- Bloco "Próximo passo" com o lembrete do Lightroom (2 a 5 âncoras, uma por clima de luz).
- Ações: `#btnCompleteUndo` ("Desfazer movimentação"), `#btnNewFolder` ("Nova pasta") e `#btnGoToBatchEdit` como `btn-primary` "Continuar para Edição em lote →".

### 8. Edição em lote (`#editWorkspace`)
- `#editStepper`: barra de vidro com 4 `.step-pill` (Pasta, Âncoras no Lightroom, Revisar, Aplicar). A ativa é sólida, as concluídas ganham a classe `done` e "✓" no `.step-num`. Esconda as `.step-arrow`.
- `#editReviewPanel`: título "Contextos de luz" em serif 34 px e `#editContextsGrid` em grade 2×2 de `.context-card`. Cada cartão mostra a foto-âncora com selo "ÂNCORA", o nome do contexto, o arquivo, "N fotos seguem esta âncora", chips de K e EV e uma fileira de 4 miniaturas + "+N" + "Ver fotos".
- `#editOrphanBanner` vira barra de vidro no rodapé da coluna, com `#btnFilterOrphans` à direita.
- **Painel direito "Ajustes"** (388 px, vidro): os `.check-card` já viram chaves com pérola pelo CSS. Agrupe as 5 opções principais num bloco e "Sobrescrever .xmp" e "Copiar máscaras locais" em outro.
- Depois vêm `#editStrengthGroup` como segmentado Suave/Normal/Forte (`.slider-pill`) e `#editTargetFilters` como pílulas com contagem.
- Rodapé: o lembrete de backup em cinza, `#btnEditTopUndo` ("Desfazer") e `#btnEditApplyMain` como `btn-primary` "Aplicar em N fotos".
- `#editSetupPanel`: siga o padrão do Início (cartão de vidro, `.drive-chip` como pílulas e `.lr-card` Classic/CC como cartões selecionáveis).

### 9. Limpeza
- **Emojis:** troque todos os emojis da interface (📖 📁 🎨 🔍 ✨ 🔄 🚀 ↩ ★ etc.) por ícones SVG de traço (1.6 px) ou só texto, inclusive no HTML gerado pelo JS.
- **Fundos e bordas do `styles.css` e `batch_edit.css`:** neutralize os fundos sólidos e as bordas de 1 px que brigarem com o vidro. Se algo ficar estranho, prefira corrigir na skin.
- **Atalho opcional:** `Shift+T` → `azSkin.toggleTheme()`.

---

## Critérios de aceite

- [ ] Os dois temas funcionam, alternam por `#btnTheme`, persistem e são compartilhados com o afterZERO Edits (chave `az-theme`).
- [ ] O fundo mostra a luz ambiente (em cinza) da foto em foco.
- [ ] Todos os botões têm pelo menos 44 px de altura (pílulas internas, mínimo 36 px).
- [ ] Nenhum emoji na interface.
- [ ] Triagem: clicar numa foto foca e atualiza o inspetor; Espaço destaca; Enter abre o zoom; o contador e "Mover N destaques" atualizam juntos.
- [ ] Filtro "Olho fechado" e "Manter só a melhor" funcionando.
- [ ] Edição em lote: os checkboxes viram chaves, os valores continuam sendo enviados como antes e "Aplicar em N" mostra o número certo.
- [ ] O app instalado (PWA) mostra a skin nova depois de recarregar, por causa do cache v3.
- [ ] `.venv/bin/pytest -v` continua passando.
- [ ] Sem requisições externas (abrir sem internet e conferir).
