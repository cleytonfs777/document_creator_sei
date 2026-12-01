import re

from playwright.async_api import Page, TimeoutError as PWTimeout

from .base_page import BasePage

# Lê o HTML do corpo (iframe do editor). Não escolhe o iframe do cabeçalho
# em /html/body/form/div[2]/div[1]/div/div/iframe.
JS_LER_SECAO = r"""(preservar) => {
    if (!window.CKEDITOR) return null;
    const editaveis = Object.values(CKEDITOR.instances).filter(e => !e.readOnly);
    if (!editaveis.length) return null;

    function caminho(el) {
        const partes = [];
        for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
            let i = 1;
            for (let s = n.previousElementSibling; s; s = s.previousElementSibling) {
                if (s.tagName === n.tagName) i++;
            }
            partes.unshift(n.tagName.toLowerCase() + "[" + i + "]");
        }
        return "/" + partes.join("/");
    }

    const proibido = "/html[1]/body[1]/form[1]/div[2]/div[1]/div[1]/div[1]/iframe[1]";
    function ehProibido(editor) {
        const raiz = editor.container && editor.container.$;
        const frame = raiz && raiz.querySelector("iframe");
        return !!(frame && caminho(frame) === proibido);
    }

    const pool = editaveis.filter(e => !ehProibido(e));
    if (!pool.length) return null;
    const marca = /assunto\s*:|texto_justificado|\[inserir texto do of[ií]cio\]|respeitosamente|atenciosamente/i;
    const timbre = /governo do estado|corpo de bombeiros/i;
    const corpo = pool.filter(e => !timbre.test(e.getData()));
    const candidatos = corpo.length ? corpo : pool;
    let alvo = preservar ? candidatos.find(e => marca.test(e.getData())) : null;
    if (!alvo) {
        alvo = candidatos.reduce((a, b) =>
            b.container.$.offsetHeight > a.container.$.offsetHeight ? b : a);
    }
    return { nome: alvo.name, html: alvo.getData() };
}"""

JS_GRAVAR_SECAO = r"""({nome, html}) => {
    const alvo = window.CKEDITOR && CKEDITOR.instances[nome];
    if (!alvo || alvo.readOnly) return null;
    alvo.setData(html);
    return nome;
}"""


class DocumentoPage(BasePage):
    """
    Cria um documento no SEI (equivalente ao gerador_documento do script Selenium).

    Deve receber uma página auxiliar: ela é navegada para a tela "Gerar Documento"
    (documento_escolher_tipo) e o editor abre numa janela nova (popup).
    """

    async def gerar(self, url_escolher_tipo: str, tipo: str, conteudo_html: str) -> str:
        print(f"[DEBUG][documento] Abrindo 'Gerar Documento' para o tipo {tipo!r}", flush=True)
        await self.goto(url_escolher_tipo)

        # a lista inicial mostra só os tipos mais usados; #ancExibirSeries mostra todos
        await self.click("#ancExibirSeries")
        opcao = self.page.locator("a.ancoraOpcao").filter(
            has_text=re.compile(rf"^\s*{re.escape(tipo)}\s*$")
        )
        try:
            await opcao.first.wait_for(state="visible", timeout=10_000)
        except PWTimeout:
            raise RuntimeError(f"Tipo de documento {tipo!r} não encontrado no SEI") from None

        # com a lista ainda sendo montada, o clique no tipo às vezes não abre o formulário
        publico = self.page.locator("#lblPublico")
        for tentativa in (1, 2):
            if not await publico.count():
                await opcao.first.click()
            try:
                await publico.wait_for(state="visible", timeout=10_000)
                break
            except PWTimeout:
                print(f"[DEBUG][documento] Formulário não abriu (tentativa {tentativa})", flush=True)
                if tentativa == 2:
                    raise RuntimeError("O formulário 'Gerar Documento' não abriu") from None

        print("[DEBUG][documento] Formulário: nível de acesso Público", flush=True)
        await publico.click()

        print("[DEBUG][documento] Salvando o formulário (cria o documento)", flush=True)
        async with self.page.context.expect_page() as popup:
            await self.page.locator("#btnSalvar").first.click()
        editor = await popup.value
        try:
            return await self._preencher_editor(editor, conteudo_html)
        finally:
            await editor.close()

    async def _preencher_editor(self, editor: Page, conteudo_html: str) -> str:
        print("[DEBUG][documento] Aguardando o editor carregar", flush=True)
        await editor.wait_for_load_state("load")
        await editor.locator(".cke_contents iframe").first.wait_for()
        await editor.wait_for_function(
            "() => window.CKEDITOR && Object.values(CKEDITOR.instances).every(e => e.status === 'ready')"
        )

        secao = await editor.evaluate(JS_LER_SECAO, True)
        if not secao or not secao.get("nome"):
            raise RuntimeError("Nenhuma seção editável encontrada no editor do SEI")

        # O HTML já é o corpo inteiro (cria_oficio). Substitui o /html/body dessa seção.
        html_final = conteudo_html

        instancia = await editor.evaluate(
            JS_GRAVAR_SECAO, {"nome": secao["nome"], "html": html_final}
        )
        if instancia is None:
            raise RuntimeError("Não foi possível gravar o corpo do documento no editor")
        print(f"[DEBUG][documento] Conteúdo inserido na seção {instancia!r}", flush=True)

        await editor.locator("a.cke_button__save").first.click()
        await editor.wait_for_load_state("networkidle")
        print("[DEBUG][documento] Documento salvo", flush=True)
        return html_final
