import pandas as pd
import streamlit as st
from gestion_semanal_data import consolidar_gestion_semanal, fmt_val, fmt_pct


def render_gestion_semanal(
    ruta_excel_base: str,
    df_prod_diaria: pd.DataFrame | None = None,
    df_aumax: pd.DataFrame | None = None,
    df_lab_semanal: pd.DataFrame | None = None,
):
    st.subheader("Gestión Semanal (Sáb–Vie)")
    st.caption("Comparación Plan vs. Real consolidando Trigo, Horas/Paradas, Harinas/Extracción y Laboratorio (sin envasado).")

    data = consolidar_gestion_semanal(
        ruta_excel_base=ruta_excel_base,
        df_prod_diaria=df_prod_diaria,
        df_aumax=df_aumax,
        df_lab_semanal=df_lab_semanal,
        fecha_desde_plan="2026-10-31",
    )
    df_sem = data["resumen_semanal"]
    df_lab_all = data["laboratorio_semanal"]

    if df_sem.empty:
        st.info("No hay semanas con plan cargado a partir del 2026-10-31.")
        return

    semanas = df_sem["inicio_sab"].tolist()
    etiquetas = {r["inicio_sab"]: f"{r['inicio_sab']}  ({r['fin_vie']})" for _, r in df_sem.iterrows()}
    semana_sel = st.selectbox(
        "Semana operativa (inicio sábado)",
        options=semanas,
        index=len(semanas) - 1,
        format_func=lambda s: etiquetas.get(s, s),
    )

    sem = df_sem[df_sem["inicio_sab"] == semana_sel].iloc[0]

    # --- BLOQUE 1: TRIGO ---
    st.markdown("### 1. Trigo — Avance vs. Plan")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Trigo Real Acumulado", fmt_val(sem["trigo_real_acum_t"], "{:,.1f}", " t"), help=f"Fuente: {sem['fuente_trigo']}")
    c2.metric("Plan Acum. Días Reales", fmt_val(sem["plan_acum_dias_real_t"], "{:,.1f}", " t"), delta=fmt_val(sem["desvio_vs_dias_real_t"], "{:+,.1f}", " t"))
    c3.metric("Avance vs. Días Reales", fmt_pct(sem["avance_vs_dias_real"], 1))
    c4.metric("Avance vs. Plan Semanal", fmt_pct(sem["avance_vs_plan_sem"], 1), help=f"Plan semanal: {fmt_val(sem['trigo_plan_sem_t'], '{:,.1f}', ' t')}")
    c5.metric("Proyección de Cierre", fmt_val(sem["proyeccion_cierre_t"], "{:,.1f}", " t"), delta=fmt_pct(sem["cumpl_proy_pct"], 1))

    # --- BLOQUE 2: HORAS / PARADAS ---
    st.markdown("### 2. Horas de Molienda y Paradas")
    h1, h2, h3, h4 = st.columns(4)
    h1.metric("Horas Plan", fmt_val(sem["horas_plan_h"], "{:,.1f}", " h"))
    h2.metric("Horas Reales", fmt_val(sem["horas_reales_h"], "{:,.1f}", " h"), delta=fmt_val(sem["dif_horas_h"], "{:+,.1f}", " h"))
    h3.metric("Eventos No Programados", fmt_val(sem["eventos_min"], "{:,.0f}", " min"))
    h4.metric("Tiempo Eventos (h)", fmt_val(sem["eventos_h"], "{:,.2f}", " h"))

    if sem["eventos_detalle"]:
        st.dataframe(pd.DataFrame(sem["eventos_detalle"]), use_container_width=True, hide_index=True)
    else:
        st.caption("Eventos no programados cargados en la semana: —")

    # --- BLOQUE 3: HARINAS / EXTRACCIÓN ---
    st.markdown("### 3. Harinas, Subproductos y Extracción")
    e1, e2, e3, e4 = st.columns(4)
    e1.metric("Plan Harina Total", fmt_val(sem["plan_harina_total_t"], "{:,.1f}", " t"))
    e2.metric("Real Harina Total", fmt_val(sem["real_harina_total_t"], "{:,.1f}", " t"))
    e3.metric("Meta Extracción", fmt_pct(sem["meta_extraccion"], 1))
    e4.metric("Extracción Real", fmt_pct(sem["extraccion_real"], 1), delta=fmt_pct(sem["desvio_extraccion"], 1, con_signo=True))

    df_prod = pd.DataFrame([
        {
            "Producto / Subproducto": p["producto"],
            "Plan (t)": fmt_val(p["plan_t"], "{:,.1f}"),
            "Real (t)": fmt_val(p["real_t"], "{:,.1f}"),
            "Desvío (t)": fmt_val(p["desvio_t"], "{:+,.1f}"),
            "Cumpl. %": fmt_pct(p["cumpl"], 1),
        }
        for p in sem["productos_semana"]
    ])
    st.dataframe(df_prod, use_container_width=True, hide_index=True)

    # --- BLOQUE 4: LABORATORIO ---
    st.markdown("### 4. Calidad de Laboratorio (Semanal)")
    if df_lab_all is not None and not df_lab_all.empty:
        lab_sem = df_lab_all[df_lab_all["inicio_sab"] == semana_sel].copy()
        if not lab_sem.empty:
            cols_visibles = [
                c for c in ["producto", "parametro", "criterio", "promedio", "desvio", "estado"]
                if c in lab_sem.columns
            ]
            st.dataframe(lab_sem[cols_visibles].fillna("—"), use_container_width=True, hide_index=True)
        else:
            st.info("Sin resultados de laboratorio consolidados para la semana seleccionada.")
    else:
        st.info("No hay datos de `poc_laboratorio_semanal` conectados en esta sesión.")