# afterZERO 2.0 — Triagem + Edição em Lote Inteligente (Canon & RAW)

Aplicação local para **Mac (Apple Silicon / Intel)** com interface visual Darkroom, app nativo (`afterZERO.app`) e suporte PWA instalável no navegador.

---

## Como abrir no dia a dia (sem digitar nada)

1. **Pelo App do Mac (mais rápido):** abra o Spotlight (`Cmd + Espaço`), digite **`afterZERO`** e aperte `Enter` (ou clique no ícone em `/Applications/afterZERO.app` — você pode arrastar para o Dock!).
2. **Pelo navegador (PWA):** com o app aberto em `http://127.0.0.1:8765`, clique no ícone de **Instalar app** na barra do Chrome/Edge/Brave para fixar como aplicativo independente.
3. **Pelo terminal (opcional):**
   ```bash
   ./run.sh --app-mode
   ```

> **Esqueceu a ordem das coisas?** Clique em **`📖 Guia Rápido`** no canto superior direito da tela a qualquer momento — o checklist fica salvo automaticamente mesmo se você fechar a janela!

---

## Cola Rápida — Passo a Passo Completo (Fluxo sem erro)

```text
[1. Triagem] → [2. Lightroom: edita 2–5 âncoras] → [3. Edição em Lote] → [4. Ler no Lightroom]
```

### Etapa 1 — Triagem no afterZERO (`★ 1. Triagem`)
1. Escolha a pasta raiz dos seus RAWs (`.CR2` / `.CR3`).
2. O afterZERO extrai previews via **ExifTool**, agrupa rajadas, detecta **olho fechado** nos 2 maiores rostos e mede a **nitidez**.
3. Revise os destaques (`Espaço` marca/desmarca 5★, `Enter` dá zoom) e clique em **`Mover Highlights`**.
4. Na tela final, clique no botão dourado **`🎨 Continuar para Edição em Lote com /highlights →`**.

---

### Etapa 2 — Editar 2 a 5 fotos-âncora no Lightroom
Escolha **1 foto representante de cada clima de luz** do evento (ex: *externo sol*, *sombra*, *cerimônia*, *pista com flash*) e edite normalmente (cor, curva, preset, perfil, exposição).

#### Se você usa **Lightroom Classic**:
1. Importe a pasta `/highlights` usando **`Adicionar`** (não mover).
2. Edite suas 2 a 5 fotos-âncora.
3. Selecione **só essas 2 a 5 fotos** e aperte **`Cmd + S`** *(salva os `.xmp` ao lado delas)*.

#### Se você usa **Adobe Lightroom Normal (CC)**:
- **Na aba `Local` (recomendado):** abra a pasta `/highlights` pela aba **Local** e edite as 2 a 5 fotos-âncora *(o Lightroom CC já grava os `.xmp` automaticamente)*.
- **Se quiser subir pra `Nuvem`:** **NÃO** suba para a nuvem ainda! Edite primeiro na aba **Local**, rode a Etapa 3 abaixo, e só na Etapa 4 mande copiar/adicionar para a Nuvem.

---

### Etapa 3 — Edição em Lote no afterZERO (`🎨 2. Edição em Lote`)
1. Selecione o drive/pasta `/highlights` (ou use os botões rápidos de **Drives** e **Pastas Recentes**).
2. Marque qual Lightroom você usa e clique em **`🔍 Escanear Pasta e Detectar Âncoras`**.
3. Confira as âncoras detectadas, os contextos de luz e ajuste as **caixas de seleção**:
   - **Ajustar Exposição** (compensa luz usando RAW linear `rawpy` + rosto/pele)
   - **Ajustar Balanço de Branco** (mantém Temp/Tint consistentes em Mireds)
   - **Ajustar Altas Luzes e Sombras** (recupera contraluz e evita estouro)
   - **Suavizar sequências/rajadas** (evita "piscadas" entre fotos tiradas em sequência)
   - **Priorizar rosto e tom de pele**
4. Clique em **`✨ Aplicar Edição em Lote`**.
   - As fotos-âncora **nunca são sobrescritas**.
   - Qualquer `.xmp` alterado antes ganha backup automático em `.afterzero_edit_backup/`.

---

### Etapa 4 — Puxar tudo pronto no Lightroom ("E depois?")

- **No Lightroom Classic:**
  1. Volte para a pasta no Lightroom Classic.
  2. Aperte **`Cmd + A`** (seleciona todas).
  3. Menu superior: **`Metadados → Ler metadados de arquivos`**.
  4. Todas as fotos se atualizam na sua frente com todos os sliders editáveis!

- **No Adobe Lightroom Normal (CC):**
  - Na aba **Local**, as fotos já aparecem editadas automaticamente.
  - Se quiser na **Nuvem**, clique agora para adicionar/copiar a pasta `/highlights` para a Nuvem — ela já sobe com todos os `.xmp` aplicados.

---

## Segurança & Desfazer (100% reversível)

- **Triagem:** cria `undo_log.json` e tem botão **`↩ Desfazer última movimentação`** (restaura de `/highlights` para a pasta raiz).
- **Edição em Lote:** cria `edit_undo_log.json` + backups em `.afterzero_edit_backup/` e tem botão **`↩ Desfazer edição em lote`** (apaga `.xmp` novos e restaura os originais).

---

## Pré-requisitos e Instalação (desenvolvimento)

- **Python 3.11+**
- **ExifTool** (`brew install exiftool`)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Gerar/atualizar o app macOS (afterZERO.app) e ícones PWA
.venv/bin/python scripts/build_mac_app.py

# Rodar testes automatizados
.venv/bin/pytest -v
```
