# afterZERO — Triagem Profissional de Fotografias Canon RAW

Aplicação local em Python (FastAPI + HTML/CSS/JS moderno) para triagem rápida e segura de arquivos RAW da Canon (`.CR2` e `.CR3`).

## Recursos principais

1. **Extração rápida via ExifTool (`-b -PreviewImage`)**
   - Lê exclusivamente arquivos `.CR2` e `.CR3` da pasta raiz informada.
   - Extrai os JPEGs embutidos em lote para uma pasta temporária oculta `.culling_cache` (com normalização automática de orientação EXIF e geração de miniaturas).
2. **Agrupamento inteligente de rajadas**
   - Combina diferença de Timestamp do EXIF (`DateTimeOriginal` / `SubSecDateTimeOriginal`) + similaridade visual (**Perceptual Hash**).
3. **Análise técnica automática (MediaPipe FaceLandmarker + OpenCV)**
   - Detecta rostos e landmarks dos olhos com MediaPipe.
   - Calcula **EAR (Eye Aspect Ratio)** exclusivamente nos **2 maiores rostos** do quadro, evitando descartar uma foto ótima por causa de figurantes ao fundo.
   - Calcula **nitidez (Variância do Laplaciano)** na região do rosto/olhos (ou no centro da imagem quando não há rostos).
   - Pré-marca automaticamente a melhor foto de cada grupo como **Highlight (5 estrelas)**.
4. **Interface Web Darkroom (localhost)**
   - Abre automaticamente no navegador local.
   - Visualização **Por Grupos (Rajadas)** ou **Grade**, filtros rápidos (**Todas**, **Pré-selecionadas (Highlights)** e **Descartadas (Olho fechado / Sem foco)**).
   - Etiquetas discretas (`Foco OK`, `Olho fechado`, `Borrada`), contador fixo no topo (`Selecionadas para Highlights: X / Total: Y`).
   - Lightbox com zoom pontual para conferir nitidez, overlay opcional de rostos/olhos e atalhos de teclado:
     - `←` / `→`: navegar entre fotos
     - `Espaço`: marcar / desmarcar Highlight (5 estrelas)
     - `Enter`: abrir / fechar ampliação (zoom)
     - `O`: mostrar / ocultar detecção de rostos e olhos no zoom
     - `Esc`: fechar zoom ou modais
     - `1` / `2` / `3`: alternar filtros rápidos
5. **Movimentação segura e reversível**
   - Cria a subpasta `highlights` dentro da pasta raiz e move **apenas** os RAWs marcados como Highlight e eventuais arquivos `.xmp` correspondentes.
   - Mantém todas as demais fotos intactas na pasta raiz.
   - Gera `undo_log.json` e oferece o botão **"Desfazer última movimentação"**.
   - Apaga automaticamente a pasta `.culling_cache` ao finalizar.

## Pré-requisitos

- **Python 3.11+**
- **ExifTool** (macOS via Homebrew: `brew install exiftool`; Linux: `sudo apt install libimage-exiftool-perl`)

## Instalação e execução

```bash
git clone https://github.com/cerradolabsoficial/afterZERO.git
cd afterZERO

# Criar ambiente virtual e instalar dependências
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Iniciar a aplicação (abre automaticamente no navegador local)
./run.sh
```

> Na primeira execução, se `models/face_landmarker.task` ainda não existir localmente, o modelo oficial do MediaPipe é baixado automaticamente.

Ou diretamente com o ambiente virtual:

```bash
.venv/bin/python app.py
```

Opções úteis:
- `--port 8765`: escolher porta HTTP local
- `--folder "/caminho/da/pasta"`: já preencher a pasta raiz na abertura
- `--no-browser`: iniciar o servidor sem abrir o navegador automaticamente

## Testes automatizados

```bash
.venv/bin/pytest -v
```
