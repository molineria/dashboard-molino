import os
from datetime import datetime, timedelta, timezone
import pandas as pd
import streamlit as st
from gestion_semanal_data import consolidar_gestion_semanal, fmt_pct, fmt_val

SUPABASE_URL_DEFAULT = "https://wyvnwrvumqpztsjyhcgx.supabase.co"
SUPABASE_KEY_DEFAULT = "sb_publishable_sXggrAG_UTWzoN_XPWL_fg_AW80e0Tc"
TZ_AR = timezone(timedelta(hours=-3))


def _resolver_credenciales_supabase(supabase_url: str | None, supabase_key: str | None):
    url = supabase_url
    key = supabase_key
    if not url:
        try:
            url = st.secrets.get("SUPABASE_URL") or st.secrets.get("supabase_url")
        except Exception:
            url = None
    if not key:
        try:
            key = st.secrets.get("SUPABASE_KEY") or st.secrets.get("supabase_key")
        except Exception:
            key = None
    url = url or os.environ.get("SUPABASE_URL") or SUPABASE_URL_DEFAULT
    key = key or os.environ.get("SUPABASE_KEY") or SUPABASE_KEY_DEFAULT
    return url, key


def _clasificar_semana(inicio_sab_str: str, fin_vie_str: str, fecha_ref) -> str:
    try:
        ini = pd.to_datetime(inicio_sab_str).date()
        fin = pd.to_datetime(fin_vie_str).date()
    except Exception:
        return "Semana"

    if ini <= fecha_ref <= fin:
        return "En curso"
    if fin < fecha_ref:
        return "Finalizada"
    return "Futuro"


def render_gestion_semanal(
    supabase_url: str | None = None,
    supabase_key: str | None = None,
    fecha_desde_plan: str = "2026-10-31",
    incluir_aumax_totales: bool = True,
):
    st.subheader("Gestión Semanal (Sáb–Vie)")
    st.caption(
        "Comparación Plan vs. Real consolidando Trigo, Horas/Paradas, Harinas/Extracción y Laboratorio (sin envasado)."
    )

    url_final, key_final = _resolver_credenciales_supabase(supabase_url, supabase_key)

    data = consolidar_gestion_semanal(
        supabase_url=url_final,
        supabase_key=key_final,
        fecha_desde_plan=fecha_desde_plan,
        incluir_aumax_totales=incluir_aumax_totales,
    )
    df_sem = data.get("resumen_semanal", pd.DataFrame())
    df_lab_all = data.get("laboratorio_semanal", pd.DataFrame())

    if df_sem is None or df_sem.empty:
        st.info(f"No hay semanas con plan cargado a partir del {fecha_desde_plan}.")
        return

    df_sem = df_sem.sort_values("inicio_sab").reset_index(drop=True)
    hoy_ar = datetime.now(TZ_AR).date()

    semanas = df_sem["inicio_sab"].tolist()
    estados_por_sem = {
        r["inicio_sab"]: _clasificar_semana(r["inicio_sab"], r["fin_vie"], hoy_ar)
        for _, r in df_sem.iterrows()
    }
    etiquetas = {
        r["inicio_sab"]: f"[{estados_por_sem[r['inicio_sab']]}]  {r['inicio_sab']}  ({r['fin_vie']})"
        for _, r in df_sem.iterrows()
    }

    idx_default = 0
    if any(est == "En curso" for est in estados_por_sem.values()):
        idx_default = next(i for i, s in enumerate(semanas) if estados_por_sem[s] == "En curso")
    elif any(est == "Finalizada" for est in estados_por_sem.values()):
        idx_default = max(i for i, s in enumerate(semanas) if estados_por_sem[s] == "Finalizada")

    semana_sel = st.selectbox(
        "Semana operativa (inicio sábado)",
        options=semanas,
        index=idx_default,
        format_func=lambda s: etiquetas.get(s, s),
    )

    sem = df_sem[df_sem["inicio_sab"] == semana_sel].iloc[0]

    # --- BLOQUE 1: TRIGO ---
    st.markdown("### 1. Trigo — Avance vs. Plan")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric(
        "Trigo Real Acumulado",
        fmt_val(sem.get("trigo_real_acum_t"), "{:,.1f}", " t"),
        help=f"Fuente: {sem.get('fuente_trigo', '—')}",
    )
    c2.metric(
        "Plan Acum. Días Reales",
        fmt_val(sem.get("plan_acum_dias_real_t"), "{:,.1f}", " t"),
        delta=fmt_val(sem.get("desvio_vs_dias_real_t"), "{:+,.1f}", " t"),
    )
    c3.metric("Avance vs. Días Reales", fmt_pct(sem.get("avance_vs_dias_real"), 1))
    c4.metric(
        "Avance vs. Plan Semanal",
        fmt_pct(sem.get("avance_vs_plan_sem"), 1),
        help=f"Plan semanal: {fmt_val(sem.get('trigo_plan_sem_t'), '{:,.1f}', ' t')}",
    )
    c5.metric(
        "Proyección de Cierre",
        fmt_val(sem.get("proyeccion_cierre_t"), "{:,.1f}", " t"),
        delta=fmt_pct(sem.get("cumpl_proy_pct"), 1),
    )

    # --- BLOQUE 2: HORAS / PARADAS ---
    st.markdown("### 2. Horas de Molienda y Paradas")
    h1, h2, h3, h4 = st.columns(4)
    h1.metric("Horas Plan", fmt_val(sem.get("horas_plan_h"), "{:,.1f}", " h"))
    h2.metric(
        "Horas Reales",
        fmt_val(sem.get("horas_reales_h"), "{:,.1f}", " h"),
        delta=fmt_val(sem.get("dif_horas_h"), "{:+,.1f}", " h"),
    )
    h3.metric("Eventos No Programados", fmt_val(sem.get("eventos_min"), "{:,.0f}", " min"))
    h4.metric("Tiempo Eventos (h)", fmt_val(sem.get("eventos_h"), "{:,.2f}", " h"))

    eventos_det = sem.get("eventos_detalle")
    if eventos_det:
        st.dataframe(pd.DataFrame(eventos_det).fillna("—"), use_container_width=True, hide_index=True)
    else:
        st.caption("Eventos no programados cargados en la semana: —")

    # --- BLOQUE 3: HARINAS / EXTRACCIÓN ---
    st.markdown("### 3. Harinas, Subproductos y Extracción")
    e1, e2, e3, e4 = st.columns(4)
    e1.metric("Plan Harina Total", fmt_val(sem.get("plan_harina_total_t"), "{:,.1f}", " t"))
    e2.metric("Real Harina Total", fmt_val(sem.get("real_harina_total_t"), "{:,.1f}", " t"))
    e3.metric("Meta Extracción", fmt_pct(sem.get("meta_extraccion"), 1))
    e4.metric(
        "Extracción Real",
        fmt_pct(sem.get("extraccion_real"), 1),
        delta=fmt_pct(sem.get("desvio_extraccion"), 1, con_signo=True),
    )

    productos_sem = sem.get("productos_semana") or []
    df_prod = pd.DataFrame([
        {
            "Producto / Subproducto": p.get("producto", "—"),
            "Plan (t)": fmt_val(p.get("plan_t"), "{:,.1f}"),
            "Real (t)": fmt_val(p.get("real_t"), "{:,.1f}"),
            "Desvío (t)": fmt_val(p.get("desvio_t"), "{:+,.1f}"),
            "Cumpl. %": fmt_pct(p.get("cumpl"), 1),
        }
        for p in productos_sem
    ])
    if not df_prod.empty:
        st.dataframe(df_prod, use_container_width=True, hide_index=True)
    else:
        st.caption("Productos y subproductos de la semana: —")

    # --- BLOQUE 4: LABORATORIO ---
    st.markdown("### 4. Calidad de Laboratorio (Semanal)")
    if df_lab_all is not None and not df_lab_all.empty:
        lab_sem = df_lab_all[df_lab_all["inicio_sab"] == semana_sel].copy()
        if not lab_sem.empty:
            cols_visibles = [
                c
                for c in ["producto", "parametro", "criterio", "promedio", "desvio", "estado"]
                if c in lab_sem.columns
            ]
            st.dataframe(lab_sem[cols_visibles].fillna("—"), use_container_width=True, hide_index=True)
        else:
            st.info("Sin resultados de laboratorio consolidados para la semana seleccionada.")
    else:
        st.info("No hay datos de `poc_laboratorio_semanal` conectados en esta sesión.")
