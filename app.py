"""Página da Matriz de Priorização. Para abrir: streamlit run app.py

Só o botão "Pontuar" chama a IA. Os pesos refazem a conta sobre as notas guardadas.
"""

import os

import streamlit as st

import pontuar_matriz as pm


def carregar_chave():
    """Usa a chave do .env; se não houver, tenta o st.secrets."""
    if not pm.tem_chave():
        try:
            os.environ["ANTHROPIC_API_KEY"] = st.secrets["ANTHROPIC_API_KEY"]
        except (KeyError, FileNotFoundError):
            pass  # sem chave em nenhum dos dois: pontuar() avisa com mensagem clara


def restaurar_pesos():
    for chave, peso in pm.PESOS_PADRAO.items():
        st.session_state[f"peso_{chave}"] = float(peso)


def mostrar_pesos():
    """Desenha os sliders e devolve o peso escolhido para cada dimensão."""
    pesos = {}
    with st.sidebar:
        st.header("Pesos")
        st.caption("Mudar pesos só refaz a conta. A IA não é chamada.")
        for titulo, eixo in (("Impacto", pm.IMPACTO), ("Esforço", pm.ESFORCO)):
            st.subheader(titulo)
            for d in eixo:
                pesos[d["chave"]] = st.slider(d["nome"], 0.0, 5.0, step=0.5, format="%.1f",
                                              key=f"peso_{d['chave']}", help=d["regua"])
        st.button("Restaurar pesos padrão", on_click=restaurar_pesos)
    return pesos


def mostrar_resultado(avaliacoes, pesos):
    try:
        pontos = pm.calcular_pontos(avaliacoes, pesos)
    except ValueError as erro:
        st.warning(str(erro))
        return

    st.plotly_chart(pm.desenhar(pontos), theme=None, key="matriz", config={"displayModeBar": False})

    st.subheader("Notas")
    uma_casa = st.column_config.NumberColumn(format="%.1f")
    st.dataframe(pm.montar_linhas(pontos), hide_index=True, height="content",
                 column_config={"Impacto": uma_casa, "Esforço": uma_casa})

    # As funções só geram os arquivos no clique, para não pesar a cada mudança de peso.
    coluna_html, coluna_csv, _ = st.columns([1, 1, 3])
    coluna_html.download_button("Baixar matriz (HTML)", lambda: pm.gerar_html(pontos),
                                "matriz.html", "text/html", on_click="ignore")
    coluna_csv.download_button("Baixar notas (CSV)", lambda: pm.gerar_csv(pontos),
                               "notas.csv", "text/csv", on_click="ignore")


st.set_page_config(page_title="Matriz de Priorização", layout="wide")
if f"peso_{pm.DIMENSOES[0]['chave']}" not in st.session_state:
    restaurar_pesos()

st.title("Matriz de Priorização")
st.write("Cole as iniciativas, uma por linha. A IA dá as notas; você decide os pesos.")
texto = st.text_area("Iniciativas", pm.INICIATIVAS.strip(), height=260)
iniciativas = pm.separar_linhas(texto)

if st.button("Pontuar", type="primary"):
    carregar_chave()
    try:
        with st.spinner(f"Pontuando {len(iniciativas)} iniciativas. Leva cerca de meio minuto..."):
            st.session_state["avaliacoes"] = pm.pontuar(iniciativas)
    except pm.ErroPontuacao as erro:
        st.error(str(erro))

pesos = mostrar_pesos()
avaliacoes = st.session_state.get("avaliacoes")
if avaliacoes:
    if [a["iniciativa"] for a in avaliacoes] != iniciativas:
        st.info("A matriz abaixo é da última pontuação. A lista mudou: clique em Pontuar para atualizar.")
    mostrar_resultado(avaliacoes, pesos)
