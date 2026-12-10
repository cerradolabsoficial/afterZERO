Cole o texto abaixo no Antigravity, dentro do projeto afterZERO (Cull):

---

Quero adotar a nova skin "Liquid Glass" (temas Branco e Preto) no afterZERO Cull. É a mesma skin que vai entrar no afterZERO Edits.

Leia primeiro `design/skin-liquid-glass/SKIN_GUIDE.md` e siga o passo a passo dele. Os outros arquivos da pasta:
- `tokens.json`: cores, tamanhos e efeitos (fonte da verdade).
- `afterzero-cull-skin.css` e `skin.js`: copie para `frontend/skin/` e ligue no `index.html` como o guia manda.
- `design-source/Cull*.dc.html`: o código das telas aprovadas (Início, Analisando, Triagem, Concluído e Edição em lote). Use como referência visual de layout e medidas; não tente rodar esses arquivos.

Regras:
1. Não renomeie nem remova ids, data-attributes ou classes usadas por `app.js` e `batch_edit.js`. Pode mover elementos e acrescentar classes.
2. O app é offline e PWA: nada de CDN, e atualize o `sw.js` (cache v3 + arquivos da skin).
3. Troque todos os emojis da interface por ícones SVG de traço.
4. Não mexa no pipeline, na análise, na movimentação de arquivos nem no `.xmp`: é só interface.

Trabalhe por etapas e me mostre cada uma:
(1) ligar CSS e JS, atualizar o `sw.js` e conferir que nada quebrou;
(2) barra superior e tela Início;
(3) tela Analisando;
(4) tela Triagem com o novo painel Inspecionar, o filtro "Olho fechado" e o botão "Manter só a melhor";
(5) tela Concluído;
(6) Edição em lote;
(7) limpeza do CSS antigo e dos emojis.

No fim, rode `.venv/bin/pytest -v`, abra o app nos dois temas e confira a lista "Critérios de aceite" do guia, item por item. Me diga o que ficou diferente do design.
