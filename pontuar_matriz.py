"""Matriz de Priorização (Esforço x Impacto) pontuada por IA.

Claude dá a nota de cada dimensão; este código pondera, classifica e desenha.
Usado pelo terminal (python pontuar_matriz.py) e pela página (app.py).
"""

import csv
import html
import io
import os
import sys
import textwrap
from pathlib import Path

import anthropic
import httpx2
import plotly.graph_objects as go
from dotenv import load_dotenv

# ============================== EDITE AQUI ==============================

# Uma iniciativa por linha, em linguagem natural.
INICIATIVAS = """
Chatbot no site para responder às perguntas frequentes dos clientes
Trocar a iluminação dos escritórios e lojas por LED
Migrar o sistema de gestão (ERP) legado para a nuvem
Lançar um programa de fidelidade integrado ao aplicativo
Digitalizar a assinatura de contratos com fornecedores
Instalar painéis solares nos centros de distribuição
Redesenhar o layout da intranet corporativa
Usar IA para prever demanda e reduzir perdas de estoque
Construir um metaverso próprio para eventos internos
Padronizar os modelos de apresentação da empresa
Renegociar os contratos de frete, consolidando cargas para rodar menos viagens
Recuperar carrinhos abandonados com e-mails automáticos
Vender com desconto, no aplicativo, os produtos próximos do vencimento
"""

# Dimensões de cada eixo: pelo menos 3 por eixo, à vontade para trocar.
#   chave: identificador sem acento nem espaço, único entre os dois eixos
#   peso:  relativo (1, 1, 1 = pesos iguais; 2, 1, 1 = a primeira vale o dobro)
#   regua: o que significa 1 e o que significa 10. É o que a IA usa para pontuar.
IMPACTO = [
    {"chave": "financeiro", "nome": "Impacto financeiro", "peso": 1,
     "regua": "1 = ganho de receita ou economia irrelevante; 10 = transforma o resultado da empresa"},
    {"chave": "estrategico", "nome": "Impacto estratégico", "peso": 1,
     "regua": "1 = sem relação com a estratégia; 10 = cria vantagem competitiva duradoura"},
    {"chave": "esg", "nome": "Sustentabilidade/ESG", "peso": 1,
     "regua": "1 = nenhum benefício ambiental, social ou de governança; 10 = benefício amplo e mensurável"},
]

# Atenção: aqui nota ALTA significa MAIS esforço (mais caro, mais demorado, mais complexo).
ESFORCO = [
    {"chave": "custo", "nome": "Custo", "peso": 1,
     "regua": "1 = custo quase nulo; 10 = um dos maiores investimentos da empresa"},
    {"chave": "tempo", "nome": "Tempo de implementação", "peso": 1,
     "regua": "1 = poucos dias; 5 = cerca de 6 meses; 10 = mais de 2 anos"},
    {"chave": "complexidade", "nome": "Complexidade técnica", "peso": 1,
     "regua": "1 = trivial, solução pronta; 10 = tecnologia imatura ou muitas integrações críticas"},
]

# Contexto usado pela IA para calibrar as notas.
CONTEXTO = "Empresa genérica de varejo, de porte médio, com lojas físicas e comércio eletrônico."

# Este modelo não aceita o parâmetro temperature (a API devolve erro 400).
MODELO = "claude-opus-5-6"
CORTE = 5.5  # meio da escala de 1 a 10; nota igual ao corte conta como "alto"

# ========================================================================

PASTA = Path(__file__).resolve().parent
SAIDA = PASTA / "matriz.html"
DIMENSOES = IMPACTO + ESFORCO
PESOS_PADRAO = {d["chave"]: d["peso"] for d in DIMENSOES}

# (impacto alto?, esforço alto?) -> quadrante
QUADRANTES = {
    (True, False): "Quick win",
    (True, True): "Grandes apostas",
    (False, False): "Incrementais",
    (False, True): "Despriorizar",
}


class ErroPontuacao(Exception):
    """Falha ao pontuar, com mensagem pronta para mostrar a quem usa."""


def separar_linhas(texto):
    return [linha.strip() for linha in texto.splitlines() if linha.strip()]


def tem_chave():
    load_dotenv(PASTA / ".env")
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def validar_dimensoes():
    for nome, eixo in (("IMPACTO", IMPACTO), ("ESFORCO", ESFORCO)):
        if len(eixo) < 3:
            raise ErroPontuacao(f"O eixo {nome} precisa de pelo menos 3 dimensões.")
    if len(PESOS_PADRAO) != len(DIMENSOES):
        raise ErroPontuacao("Há dimensões com a mesma 'chave'.")


# ---------------------------- 1. A IA pontua ----------------------------

def montar_ferramenta():
    """Monta o formato JSON da resposta a partir das dimensões configuradas."""
    nota = {
        "type": "object",
        "properties": {
            "justificativa": {"type": "string", "description": "Uma frase curta, até 20 palavras."},
            "nota": {"type": "integer", "enum": list(range(1, 11))},
        },
        "required": ["justificativa", "nota"],
        "additionalProperties": False,
    }
    chaves = [d["chave"] for d in DIMENSOES]
    avaliacao = {
        "type": "object",
        "properties": {
            "id": {"type": "integer", "description": "Número da iniciativa na lista."},
            "nome_curto": {"type": "string", "description": "Rótulo de 2 a 4 palavras, até 28 caracteres."},
            "notas": {
                "type": "object",
                "properties": {c: nota for c in chaves},
                "required": chaves,
                "additionalProperties": False,
            },
        },
        "required": ["id", "nome_curto", "notas"],
        "additionalProperties": False,
    }
    return {
        "name": "registrar_pontuacao",
        "description": "Registra as notas de todas as iniciativas, uma avaliação por iniciativa.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"avaliacoes": {"type": "array", "items": avaliacao}},
            "required": ["avaliacoes"],
            "additionalProperties": False,
        },
    }


def montar_prompt(iniciativas):
    reguas = "\n".join(f"- {d['chave']} ({d['nome']}): {d['regua']}" for d in DIMENSOES)
    lista = "\n".join(f"{i}. {texto}" for i, texto in enumerate(iniciativas, 1))
    return f"""Pontue cada iniciativa em cada dimensão, com nota inteira de 1 a 10.

Contexto: {CONTEXTO}

Dimensões e réguas:
{reguas}

Critérios:
- Avalie cada dimensão isoladamente: uma iniciativa pode ser forte em uma e fraca em outra.
- Compare as iniciativas entre si e use a escala inteira quando as diferenças justificarem.
- A justificativa explica o motivo concreto da nota, em português.
- Não calcule médias nem classifique em quadrantes; isso é feito depois, pelo código.

<iniciativas>
{lista}
</iniciativas>

Registre o resultado com uma única chamada à ferramenta registrar_pontuacao, cobrindo todas as iniciativas."""


def extrair_avaliacoes(resposta, iniciativas):
    """Confere a resposta e devolve as avaliações na ordem da lista original."""
    if resposta.stop_reason == "max_tokens":
        raise ErroPontuacao("A lista é longa demais para uma única pontuação. Divida em partes.")
    if resposta.stop_reason == "refusal":
        raise ErroPontuacao("A IA recusou pontuar esta lista. Revise o texto das iniciativas.")
    chamadas = [b for b in resposta.content if b.type == "tool_use"]
    if resposta.stop_reason != "tool_use" or len(chamadas) != 1:
        raise ErroPontuacao("A IA não devolveu a pontuação no formato esperado. Tente de novo.")
    avaliacoes = sorted(chamadas[0].input["avaliacoes"], key=lambda a: a["id"])
    if [a["id"] for a in avaliacoes] != list(range(1, len(iniciativas) + 1)):
        raise ErroPontuacao("A IA pulou ou repetiu iniciativas. Tente de novo.")
    return [{**a, "iniciativa": texto} for a, texto in zip(avaliacoes, iniciativas)]


def pontuar(iniciativas):
    """Chama a IA uma vez e devolve as notas por dimensão, sem ponderar.

    Cada item: {"id", "iniciativa", "nome_curto", "notas": {chave: {"nota", "justificativa"}}}.
    Em caso de falha, levanta ErroPontuacao.
    """
    validar_dimensoes()
    if not iniciativas:
        raise ErroPontuacao("A lista de iniciativas está vazia.")
    if not tem_chave():
        raise ErroPontuacao("Falta a chave da API: preencha ANTHROPIC_API_KEY no .env (local) ou nos Secrets (Streamlit Cloud).")
    try:
        with anthropic.Anthropic().beta.messages.stream(
            model=MODELO,
            max_tokens=64000,
            output_config={"effort": "medium"},
            tools=[montar_ferramenta()],
            messages=[{"role": "user", "content": montar_prompt(iniciativas)}],
            # Se o modelo recusar o pedido, a API tenta outro modelo na mesma chamada.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as fluxo:
            resposta = fluxo.get_final_message()
    except anthropic.AuthenticationError as erro:
        raise ErroPontuacao("Chave da API recusada. Confira ANTHROPIC_API_KEY.") from erro
    except anthropic.RateLimitError as erro:
        raise ErroPontuacao("Limite de uso da API atingido. Espere um pouco e tente de novo.") from erro
    except anthropic.APIStatusError as erro:
        raise ErroPontuacao(f"A API devolveu o erro {erro.status_code}: {erro.message}") from erro
    except (anthropic.APIConnectionError, httpx2.HTTPError) as erro:
        raise ErroPontuacao("Falha de conexão com a API. Confira a internet ou o proxy.") from erro
    return extrair_avaliacoes(resposta, iniciativas)


# --------------------------- 2. O código pondera ---------------------------

def media_ponderada(notas, eixo, pesos):
    total = sum(pesos[d["chave"]] for d in eixo)
    return sum(notas[d["chave"]]["nota"] * pesos[d["chave"]] for d in eixo) / total


def calcular_pontos(avaliacoes, pesos=PESOS_PADRAO):
    """Transforma notas em pontos da matriz. É só conta: não chama a IA."""
    for nome, eixo in (("Impacto", IMPACTO), ("Esforço", ESFORCO)):
        valores = [pesos[d["chave"]] for d in eixo]
        if min(valores) < 0 or sum(valores) == 0:
            raise ValueError(f"O eixo {nome} precisa de pelo menos um peso maior que zero.")
    pontos = []
    for a in avaliacoes:
        impacto = media_ponderada(a["notas"], IMPACTO, pesos)
        esforco = media_ponderada(a["notas"], ESFORCO, pesos)
        pontos.append({
            "id": a["id"],
            "texto": a["iniciativa"],
            "nome": a["nome_curto"],
            "notas": a["notas"],
            "pesos": pesos,
            "impacto": impacto,
            "esforco": esforco,
            "quadrante": QUADRANTES[impacto >= CORTE, esforco >= CORTE],
        })
    ordem = list(QUADRANTES.values())
    return sorted(pontos, key=lambda p: (ordem.index(p["quadrante"]), p["esforco"] - p["impacto"], p["id"]))


# ---------------------------- 3. O código desenha ----------------------------

LARGURA, ALTURA = 1000, 720
MARGEM = {"l": 70, "r": 30, "t": 90, "b": 70}
ESCALA = (0.2, 10.8)  # folga para os nomes dos quadrantes não encostarem nos pontos
PX_X = (LARGURA - MARGEM["l"] - MARGEM["r"]) / (ESCALA[1] - ESCALA[0])
PX_Y = (ALTURA - MARGEM["t"] - MARGEM["b"]) / (ESCALA[1] - ESCALA[0])
RAIO = 12  # raio do marcador, em pixels

AZUL, CINZA, TINTA, TINTA_2 = "#257de0", "#666666", "#191919", "#666666"
FONTE = 'system-ui, -apple-system, "Segoe UI", sans-serif'


def esc(texto):
    return html.escape(str(texto), quote=False)


def num(valor):
    return f"{valor:.1f}".replace(".", ",")


def afastar_marcadores(pontos):
    """Desloca um pouco marcadores que se cobririam, sem trocá-los de quadrante."""
    passos = sorted(
        ((dx, dy) for dx in range(-4, 5) for dy in range(-4, 5)),
        key=lambda p: (p[0] ** 2 + p[1] ** 2, -abs(p[1]), -p[1]),  # no empate, afasta para cima
    )
    ocupados = []
    for p in pontos:
        p["x"], p["y"] = p["esforco"], p["impacto"]
        for dx, dy in passos:
            x = p["esforco"] + dx * RAIO / PX_X
            y = p["impacto"] + dy * RAIO / PX_Y
            mesmo_lado = QUADRANTES[y >= CORTE, x >= CORTE] == p["quadrante"]
            livre = all(
                ((x - ox) * PX_X) ** 2 + ((y - oy) * PX_Y) ** 2 >= (2 * RAIO + 2) ** 2
                for ox, oy in ocupados
            )
            if mesmo_lado and livre:
                p["x"], p["y"] = x, y
                break
        ocupados.append((p["x"], p["y"]))


def posicionar_rotulos(pontos):
    """Escolhe, para cada rótulo, o lado do marcador com menos sobreposição."""
    def px(p):
        return (p["x"] - ESCALA[0]) * PX_X, (p["y"] - ESCALA[0]) * PX_Y

    largura_total, altura_total = LARGURA - MARGEM["l"] - MARGEM["r"], ALTURA - MARGEM["t"] - MARGEM["b"]
    caixas = [(x - RAIO, y - RAIO, x + RAIO, y + RAIO) for x, y in map(px, pontos)]
    # Reserva os cantos, onde ficam os nomes dos quadrantes.
    for x0 in (0, largura_total - 180):
        for y0 in (0, altura_total - 36):
            caixas.append((x0, y0, x0 + 180, y0 + 36))

    def sobreposicao(a, b):
        return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))

    for p in pontos:
        x, y = px(p)
        larg, alt, folga = 7.2 * len(p["nome"]), 18, RAIO + 2
        opcoes = {
            "middle right": (x + folga, y - alt / 2, x + folga + larg, y + alt / 2),
            "middle left": (x - folga - larg, y - alt / 2, x - folga, y + alt / 2),
            "top center": (x - larg / 2, y + folga, x + larg / 2, y + folga + alt),
            "bottom center": (x - larg / 2, y - folga - alt, x + larg / 2, y - folga),
        }

        def custo(caixa):
            fora = max(0, -caixa[0]) + max(0, caixa[2] - largura_total)
            fora += max(0, -caixa[1]) + max(0, caixa[3] - altura_total)
            return fora * alt * 2 + sum(sobreposicao(caixa, c) for c in caixas)

        p["posicao"] = min(opcoes, key=lambda o: custo(opcoes[o]))
        caixas.append(opcoes[p["posicao"]])


def montar_tooltip(p):
    titulo_iniciativa = "<br>".join(esc(t) for t in textwrap.wrap(p["texto"], 70))
    linhas = [f"<b>{titulo_iniciativa}</b>", p["quadrante"]]
    for titulo, valor, eixo in (("Impacto", p["impacto"], IMPACTO), ("Esforço", p["esforco"], ESFORCO)):
        linhas.append(f"<br><b>{titulo}: {num(valor)}</b>")
        for d in eixo:
            nota = p["notas"][d["chave"]]
            pesos = [p["pesos"][e["chave"]] for e in eixo]
            peso = f" (peso {p['pesos'][d['chave']]})" if len(set(pesos)) > 1 else ""
            motivo = "<br>   ".join(esc(t) for t in textwrap.wrap(nota["justificativa"], 70))
            linhas.append(f"{esc(d['nome'])}{peso}: <b>{nota['nota']}</b><br>   {motivo}")
    return "<br>".join(linhas)


def desenhar(pontos):
    afastar_marcadores(pontos)
    posicionar_rotulos(pontos)
    fig = go.Figure()
    fig.add_shape(type="rect", x0=ESCALA[0], x1=CORTE, y0=CORTE, y1=ESCALA[1],
                  fillcolor=AZUL, opacity=0.06, line_width=0, layer="below")
    fig.add_vline(x=CORTE, line={"color": "#8a8a8a", "width": 1, "dash": "dash"}, layer="below")
    fig.add_hline(y=CORTE, line={"color": "#8a8a8a", "width": 1, "dash": "dash"}, layer="below")

    for (alto_impacto, alto_esforco), nome in QUADRANTES.items():
        fig.add_annotation(
            text=f"<b>{nome}</b>", showarrow=False,
            x=ESCALA[1] if alto_esforco else ESCALA[0], xanchor="right" if alto_esforco else "left",
            y=ESCALA[1] if alto_impacto else ESCALA[0], yanchor="top" if alto_impacto else "bottom",
            xshift=-8 if alto_esforco else 8, yshift=-6 if alto_impacto else 6,
            font={"size": 16, "color": AZUL if nome == "Quick win" else TINTA_2},
        )

    cores = [AZUL if p["quadrante"] == "Quick win" else CINZA for p in pontos]
    fig.add_trace(go.Scatter(
        x=[p["x"] for p in pontos], y=[p["y"] for p in pontos], mode="markers+text",
        marker={"size": 2 * RAIO, "color": cores, "line": {"color": "white", "width": 2}},
        text=[esc(p["nome"]) for p in pontos], textposition=[p["posicao"] for p in pontos],
        textfont={"size": 13, "color": TINTA}, cliponaxis=False,
        hovertext=[montar_tooltip(p) for p in pontos], hovertemplate="%{hovertext}<extra></extra>",
    ))
    # Número da iniciativa dentro do marcador, para achar a linha na tabela.
    fig.add_trace(go.Scatter(
        x=[p["x"] for p in pontos], y=[p["y"] for p in pontos], mode="text",
        text=[str(p["id"]) for p in pontos], textfont={"size": 11, "color": "white"}, hoverinfo="skip",
    ))

    eixo = {"range": ESCALA, "tickvals": list(range(1, 11)), "gridcolor": "#efefef", "zeroline": False,
            "fixedrange": True, "tickfont": {"color": TINTA_2}}
    fig.update_layout(
        width=LARGURA, height=ALTURA, margin=MARGEM, showlegend=False,
        plot_bgcolor="white", paper_bgcolor="white", font={"family": FONTE, "color": TINTA},
        title={"text": "Matriz de Priorização<br><sup>Passe o mouse sobre um ponto para ver "
                       "as notas e as justificativas</sup>", "x": 0.02, "font": {"size": 22}},
        xaxis={**eixo, "title": "Esforço (1 = baixo, 10 = alto)"},
        yaxis={**eixo, "title": "Impacto (1 = baixo, 10 = alto)"},
        hoverlabel={"bgcolor": "white", "bordercolor": "#c2c2c2", "align": "left",
                    "font": {"size": 12, "color": TINTA, "family": FONTE}},
    )
    return fig


def montar_linhas(pontos):
    """Uma linha por iniciativa, com eixos e notas; base da tabela em HTML e na página."""
    return [{
        "#": p["id"], "Iniciativa": p["texto"], "Quadrante": p["quadrante"],
        "Impacto": p["impacto"], **{d["nome"]: p["notas"][d["chave"]]["nota"] for d in IMPACTO},
        "Esforço": p["esforco"], **{d["nome"]: p["notas"][d["chave"]]["nota"] for d in ESFORCO},
    } for p in pontos]


def gerar_csv(pontos):
    """CSV no padrão do Excel brasileiro: ponto e vírgula, vírgula decimal e acentos."""
    linhas = []
    for linha, p in zip(montar_linhas(pontos), pontos):
        linha["Impacto"], linha["Esforço"] = num(p["impacto"]), num(p["esforco"])
        for d in DIMENSOES:
            linha[f"Peso: {d['nome']}"] = str(p["pesos"][d["chave"]]).replace(".", ",")
            linha[f"Justificativa: {d['nome']}"] = p["notas"][d["chave"]]["justificativa"]
        linhas.append(linha)
    texto = io.StringIO()
    escritor = csv.DictWriter(texto, fieldnames=list(linhas[0]), delimiter=";", lineterminator="\r\n")
    escritor.writeheader()
    escritor.writerows(linhas)
    return texto.getvalue().encode("utf-8-sig")


def gerar_html(pontos):
    """Página independente (abre sem internet) com a matriz e a tabela de notas."""
    grafico = desenhar(pontos).to_html(full_html=False, include_plotlyjs=True,
                                       config={"displaylogo": False, "displayModeBar": False})
    linhas = montar_linhas(pontos)
    cabecalho = "".join(f"<th>{esc(t)}</th>" for t in linhas[0])
    corpo = "\n".join(
        "<tr>" + "".join(f"<td>{num(v) if isinstance(v, float) else esc(v)}</td>" for v in linha.values()) + "</tr>"
        for linha in linhas
    )
    pesos = "; ".join(f"{esc(d['nome'])} {pontos[0]['pesos'][d['chave']]}" for d in DIMENSOES)
    return f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8"><title>Matriz de Priorização</title>
<style>
body {{ font-family: {FONTE}; color: {TINTA}; background: white; margin: 16px auto; width: {LARGURA}px; }}
table {{ border-collapse: collapse; font-size: 13px; width: 100%; }}
th, td {{ border-bottom: 1px solid #e7e7e7; padding: 6px 8px; text-align: left; }}
th {{ color: {TINTA_2}; vertical-align: bottom; }}
td:nth-child(4), td:nth-child({5 + len(IMPACTO)}) {{ font-weight: 600; }}
p {{ color: {TINTA_2}; font-size: 13px; }}
</style></head><body>
{grafico}
<table><thead><tr>{cabecalho}</tr></thead><tbody>
{corpo}
</tbody></table>
<p>Notas de 1 a 10 dadas por IA; médias ponderadas calculadas pelo código. Corte dos quadrantes: {num(CORTE)}.
Pesos: {pesos}. Pontos coincidentes aparecem ligeiramente afastados; os valores exatos estão no tooltip e na tabela.</p>
</body></html>"""


# -------------------------------- Execução --------------------------------

def main():
    sys.stdout.reconfigure(encoding="utf-8")
    iniciativas = separar_linhas(INICIATIVAS)
    print(f"Pontuando {len(iniciativas)} iniciativas em {len(DIMENSOES)} dimensões com {MODELO}...")
    try:
        pontos = calcular_pontos(pontuar(iniciativas))
    except (ErroPontuacao, ValueError) as erro:
        sys.exit(str(erro))
    for p in pontos:
        print(f"{p['id']:>3}. {p['nome']:<30} impacto {num(p['impacto']):>4} | "
              f"esforço {num(p['esforco']):>4} | {p['quadrante']}")
    SAIDA.write_text(gerar_html(pontos), encoding="utf-8")
    print(f"\nMatriz salva em: {SAIDA}")


if __name__ == "__main__":
    main()
