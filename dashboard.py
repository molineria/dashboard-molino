import json
import os
import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from datetime import datetime, timezone, timedelta
from supabase import create_client
from vista_gestion_semanal import render_gestion_semanal

try:
    from google import genai
    from google.genai import types
except Exception:
    genai = None
    types = None

st.set_page_config(page_title="Dashboard Molino de Trigo", layout="wide", page_icon="🌾")

SUPABASE_URL = "https://wyvnwrvumqpztsjyhcgx.supabase.co"
SUPABASE_KEY = "sb_publishable_sXggrAG_UTWzoN_XPWL_fg_AW80e0Tc"
TZ_AR = timezone(timedelta(hours=-3))


@st.cache_resource(ttl=600)
def init_supabase():
    return create_client(SUPABASE_URL, SUPABASE_KEY)


supabase = init_supabase()


def obtener_gemini_api_key():
    try:
        if "GEMINI_API_KEY" in st.secrets:
            return st.secrets["GEMINI_API_KEY"]
    except Exception:
        pass
    return os.environ.get("GEMINI_API_KEY")


def analizar_foto_scada_actividad(image_bytes: bytes, mime_type: str = "image/jpeg") -> dict:
    """Analiza la foto del SCADA y devuelve actividad (Trasilado/Envasado), cadena, origen, destino y productos."""
    vacio = {
        "actividad": "Trasilado",
        "cadena": "",
        "origen_detectado": "",
        "destino_detectado": "",
        "producto_origen": "",
        "producto_destino": "",
    }
    api_key = obtener_gemini_api_key()
    if not api_key or genai is None or types is None:
        return vacio

    client = genai.Client(api_key=api_key)
    prompt = (
        "Analizá esta captura de pantalla del SCADA de un molino harinero. "
        "Determiná si la cadena corresponde a 'Trasilado' o 'Envasado' "
        "(si el destino es 'Envasadora' o la cadena es hacia Envasadora, es 'Envasado'; "
        "si mueve producto entre silos o hacia Silo de Envase/Pasta/Molino sin envasar, es 'Trasilado'). "
        "Ignorá el estado de marcha/arranque y no calcules kilos. "
        "Devolvé SOLO un JSON válido con las claves exactas: "
        "actividad, cadena, origen_detectado, destino_detectado, producto_origen, producto_destino."
    )

    resp = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=[
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
            prompt,
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0,
        ),
    )
    data = json.loads(resp.text or "{}")
    act = data.get("actividad")
    if act not in ("Trasilado", "Envasado"):
        act = "Trasilado"
    return {
        "actividad": act,
        "cadena": str(data.get("cadena") or ""),
        "origen_detectado": str(data.get("origen_detectado") or ""),
        "destino_detectado": str(data.get("destino_detectado") or ""),
        "producto_origen": str(data.get("producto_origen") or ""),
        "producto_destino": str(data.get("producto_destino") or ""),
    }


def render_vista_solo_operario_foto(supabase_client):
    SILOS_Y_DESTINOS_COMUNES = [
    "",
    "Silo Envase",
    "Silo Pasta",
    "Silo Molino",
    "Envasadora",
    "Silo 1",
    "Silo 2",
    "Silo 3",
    "Silo 4",
]

PRODUCTOS_COMUNES = [
    "",
    "pan",
    "pasta",
    "semolin",
    "4/0",
]

CADENAS_COMUNES = [
    "",
    "Traslado entre silos",
    "Envío a envasadora",
    "Envase harina pan",
    "Envío a Silo Envase",
    "Envío a Silo Pasta",
    "Envío a Silo Molino",
]


def _resolver_indice_opcion(valor_detectado: str, opciones: list[str]) -> int:
    limpio = (valor_detectado or "").strip().lower()
    if not limpio:
        return 0
    for idx, op in enumerate(opciones):
        if op and op.lower() == limpio:
            return idx
    for idx, op in enumerate(opciones):
        if op and (limpio in op.lower() or op.lower() in limpio):
            return idx
    return 0


def render_vista_solo_operario_foto(supabase_client):
    """Vista rápida e intuitiva para operarios: sube o toma foto, ajusta con selectores y guarda."""
    st.markdown("### 📸 Carga Rápida — Trasilado / Envasado")
    st.caption("Sacá o subí la foto de la pantalla del SCADA, verificá con los selectores y guardá.")

    col_sub, col_cam = st.columns(2)
    with col_sub:
        foto_archivo = st.file_uploader(
            "Subir captura / galería",
            type=["jpg", "jpeg", "png"],
            key="foto_operario_solo",
        )
    with col_cam:
        foto_camara = st.camera_input("Sacar foto ahora", key="camara_operario_solo")

    foto = foto_camara if foto_camara is not None else foto_archivo

    if foto is not None:
        img_bytes = foto.getvalue()
        st.image(img_bytes, caption="Vista previa de la captura", width="stretch")

        foto_sig = f"{len(img_bytes)}:{hash(img_bytes)}"
        if st.session_state.get("foto_sig_actual") != foto_sig:
            with st.spinner("Leyendo captura del SCADA..."):
                try:
                    st.session_state["analisis_foto_actual"] = analizar_foto_scada_actividad(
                        img_bytes, foto.type or "image/jpeg"
                    )
                    st.session_state["error_lectura_foto"] = None
                except Exception as e:
                    st.session_state["error_lectura_foto"] = str(e)
                    st.session_state["analisis_foto_actual"] = {
                        "actividad": "Trasilado",
                        "cadena": "",
                        "origen_detectado": "",
                        "destino_detectado": "",
                        "producto_origen": "",
                        "producto_destino": "",
                    }
                st.session_state["foto_sig_actual"] = foto_sig

        if st.session_state.get("error_lectura_foto"):
            st.warning(
                "No se pudo completar la lectura automática de la imagen. "
                "Podés elegir las opciones abajo y guardar igual con la foto."
            )

        datos = st.session_state.get("analisis_foto_actual") or {}

        with st.form("form_confirmar_foto_operario"):
            act_def = datos.get("actividad") if datos.get("actividad") in ("Trasilado", "Envasado") else "Trasilado"
            actividad = st.selectbox(
                "Actividad",
                ["Trasilado", "Envasado"],
                index=0 if act_def == "Trasilado" else 1,
            )

            cadena_det = str(datos.get("cadena") or "").strip()
            idx_cad = _resolver_indice_opcion(cadena_det, CADENAS_COMUNES)
            col_c1, col_c2 = st.columns(2)
            with col_c1:
                cadena_sel = st.selectbox("Cadena habitual", CADENAS_COMUNES, index=idx_cad)
            with col_c2:
                cadena_extra = st.text_input(
                    "Otra cadena (si no está en la lista)",
                    value="" if idx_cad > 0 else cadena_det,
                )

            origen_det = str(datos.get("origen_detectado") or "").strip()
            destino_det = str(datos.get("destino_detectado") or "").strip()
            prod_orig_det = str(datos.get("producto_origen") or "").strip()
            prod_dest_det = str(datos.get("producto_destino") or "").strip()

            c1, c2 = st.columns(2)
            with c1:
                idx_orig = _resolver_indice_opcion(origen_det, SILOS_Y_DESTINOS_COMUNES)
                origen_sel = st.selectbox("Origen", SILOS_Y_DESTINOS_COMUNES, index=idx_orig)
                origen_txt = st.text_input("Origen manual / detalle", value="" if idx_orig > 0 else origen_det)

                idx_po = _resolver_indice_opcion(prod_orig_det, PRODUCTOS_COMUNES)
                prod_orig_sel = st.selectbox("Producto Origen", PRODUCTOS_COMUNES, index=idx_po)
                prod_orig_txt = st.text_input("Otro producto origen", value="" if idx_po > 0 else prod_orig_det)

            with c2:
                idx_dest = _resolver_indice_opcion(destino_det, SILOS_Y_DESTINOS_COMUNES)
                destino_sel = st.selectbox("Destino", SILOS_Y_DESTINOS_COMUNES, index=idx_dest)
                destino_txt = st.text_input("Destino manual / detalle", value="" if idx_dest > 0 else destino_det)

                idx_pd = _resolver_indice_opcion(prod_dest_det, PRODUCTOS_COMUNES)
                prod_dest_sel = st.selectbox("Producto Destino", PRODUCTOS_COMUNES, index=idx_pd)
                prod_dest_txt = st.text_input("Otro producto destino", value="" if idx_pd > 0 else prod_dest_det)

            if st.form_submit_button("✅ Registrar Actividad", type="primary"):
                cadena_final = (cadena_extra or cadena_sel or f"{actividad} desde captura").strip()
                origen_final = (origen_txt or origen_sel).strip() or None
                destino_final = (destino_txt or destino_sel).strip() or None
                prod_orig_final = (prod_orig_txt or prod_orig_sel).strip() or None
                prod_dest_final = (prod_dest_txt or prod_dest_sel).strip() or None

                payload = {
                    "fecha_hora_evento": datetime.now(TZ_AR).isoformat(),
                    "actividad": actividad,
                    "cadena": cadena_final,
                    "origen_detectado": origen_final,
                    "destino_detectado": destino_final,
                    "producto_origen": prod_orig_final,
                    "producto_destino": prod_dest_final,
                    "origen_registro": "app_foto",
                }
                try:
                    supabase_client.table("eventos_transilado_envasado").insert(payload).execute()
                    st.session_state["ultimo_registro_operario"] = {
                        "hora": datetime.now(TZ_AR).strftime("%H:%M"),
                        "actividad": actividad,
                        "cadena": cadena_final,
                        "origen": origen_final or "-",
                        "destino": destino_final or "-",
                        "producto": prod_dest_final or prod_orig_final or "-",
                    }
                    st.success(f"✅ Registrado: {actividad} — {cadena_final}")
                    st.session_state.pop("analisis_foto_actual", None)
                    st.session_state.pop("foto_sig_actual", None)
                    st.session_state.pop("error_lectura_foto", None)
                except Exception as e:
                    st.error(f"❌ Error al guardar en Supabase: {e}")

    ultimo = st.session_state.get("ultimo_registro_operario")
    if ultimo:
        st.divider()
        st.caption("Último movimiento guardado en este dispositivo")
        st.info(
            f"**{ultimo['hora']} hs** · **{ultimo['actividad']}** · Cadena: **{ultimo['cadena']}** · "
            f"Origen: {ultimo['origen']} → Destino: {ultimo['destino']} · Producto: {ultimo['producto']}"
        )


def render_historial_trasilado_envasado(supabase_client, fecha_defecto_iso: str | None = None):
    """Muestra los eventos de Trasilado y Envasado filtrados por día (por defecto, último día finalizado)."""
    st.subheader("🔄 Registro de Trasilados y Envasados")
    try:
        res = (
            supabase_client.table("eventos_transilado_envasado")
            .select(
                "fecha_hora_evento, actividad, cadena, origen_detectado, destino_detectado, "
                "producto_origen, producto_destino, origen_registro"
            )
            .order("fecha_hora_evento", desc=True)
            .limit(300)
            .execute()
        )
        df_ev = pd.DataFrame(res.data or [])
        if df_ev.empty:
            st.info("Aún no hay registros de trasilado o envasado.")
            return

        dt_ar = pd.to_datetime(df_ev["fecha_hora_evento"], format="ISO8601", utc=True).dt.tz_convert(TZ_AR)
        df_ev["fecha_dia"] = dt_ar.dt.strftime("%Y-%m-%d")
        df_ev["fecha_hora_evento"] = dt_ar.dt.strftime("%d/%m/%Y %H:%M")

        fechas_ev = sorted(df_ev["fecha_dia"].dropna().unique().tolist(), reverse=True)
        hoy_ar_str = datetime.now(TZ_AR).strftime("%Y-%m-%d")

        if fecha_defecto_iso and fecha_defecto_iso in fechas_ev:
            fecha_ini_str = fecha_defecto_iso
        else:
            cerradas_ev = [f for f in fechas_ev if f < hoy_ar_str]
            fecha_ini_str = cerradas_ev[0] if cerradas_ev else fechas_ev[0]

        fecha_ini_date = datetime.strptime(fecha_ini_str, "%Y-%m-%d").date()

        col_f1, col_f2 = st.columns([1.2, 1])
        with col_f1:
            fecha_sel_ev = st.date_input(
                "Consultar fecha (Trasilados y Envasados)",
                value=fecha_ini_date,
                key="calendario_trasilados_envasados",
            )
        with col_f2:
            filtro_act = st.selectbox(
                "Filtrar actividad",
                ["Todas", "Trasilado", "Envasado"],
                key="filtro_act_te",
            )

        fecha_sel_ev_str = fecha_sel_ev.isoformat()
        df_filtrado = df_ev[df_ev["fecha_dia"] == fecha_sel_ev_str].copy()

        if filtro_act != "Todas":
            df_filtrado = df_filtrado[df_filtrado["actividad"] == filtro_act].copy()

        if df_filtrado.empty:
            st.info(f"No hay registros de trasilado o envasado para el {fecha_sel_ev.strftime('%d/%m/%Y')}.")
            return

        cols_mostrar = [
            "fecha_hora_evento",
            "actividad",
            "cadena",
            "origen_detectado",
            "destino_detectado",
            "producto_origen",
            "producto_destino",
            "origen_registro",
        ]
        st.dataframe(
            df_filtrado[cols_mostrar],
            width="stretch",
            hide_index=True,
            column_config={
                "fecha_hora_evento": "Fecha / Hora",
                "actividad": "Actividad",
                "cadena": "Cadena",
                "origen_detectado": "Origen",
                "destino_detectado": "Destino",
                "producto_origen": "Prod. Origen",
                "producto_destino": "Prod. Destino",
                "origen_registro": "Vía",
            },
        )
    except Exception as e:
        st.error(f"Error al consultar trasilados/envasados: {e}")


# Control de acceso: permite abrir directo en modo operario (?rol=operario) o elegir desde la barra lateral
rol_url = str(st.query_params.get("rol", "")).lower()
modo_acceso = st.sidebar.radio(
    "Modo de Acceso",
    ["Operario (Solo Foto)", "Dashboard Completo"],
    index=0 if rol_url == "operario" else 1,
    key="modo_acceso_app",
)

if modo_acceso == "Operario (Solo Foto)":
    render_vista_solo_operario_foto(supabase)
    st.stop()


def cargar_datos():
    res_cabecera = supabase.table("poc_registro_produccion").select("*").order("fecha", desc=True).execute()
    df_cabecera = pd.DataFrame(res_cabecera.data)

    res_productos = supabase.table("poc_produccion_productos").select("*").execute()
    df_productos = pd.DataFrame(res_productos.data)

    res_paradas = supabase.table("poc_paradas").select("*").execute()
    df_paradas = pd.DataFrame(res_paradas.data) if res_paradas.data else pd.DataFrame()

    try:
        res_acopio = supabase.table("poc_stock_acopio").select("*").order("fecha", desc=True).execute()
        df_acopio = pd.DataFrame(res_acopio.data) if res_acopio.data else pd.DataFrame()
    except Exception:
        df_acopio = pd.DataFrame()

    try:
        res_sem = supabase.table("poc_gestion_semanal").select("*").order("inicio_sab", desc=True).execute()
        df_sem = pd.DataFrame(res_sem.data) if res_sem.data else pd.DataFrame()
    except Exception:
        df_sem = pd.DataFrame()

    try:
        res_lab = supabase.table("poc_laboratorio_semanal").select("*").execute()
        df_lab = pd.DataFrame(res_lab.data) if res_lab.data else pd.DataFrame()
    except Exception:
        df_lab = pd.DataFrame()

    try:
        res_ev = supabase.table("poc_eventos_semanales").select("*").execute()
        df_ev = pd.DataFrame(res_ev.data) if res_ev.data else pd.DataFrame()
    except Exception:
        df_ev = pd.DataFrame()

    return df_cabecera, df_productos, df_paradas, df_acopio, df_sem, df_lab, df_ev


def parsear_horas_a_decimal(val):
    if not val or str(val).lower() == "none":
        return 0.0
    try:
        partes = str(val).split(":")
        h = float(partes[0])
        m = float(partes[1]) if len(partes) > 1 else 0.0
        s = float(partes[2]) if len(partes) > 2 else 0.0
        return h + (m / 60.0) + (s / 3600.0)
    except Exception:
        return 0.0


def obtener_horas_netas_str(row):
    hn = row.get("horas_netas")
    if hn and str(hn).lower() not in ("none", "nan", ""):
        return str(hn)
    hm = row.get("horas_marcha")
    if hm and str(hm).lower() not in ("none", "nan", ""):
        return str(hm)
    return "08:00:00"


def fmt_kg(val):
    num = float(pd.to_numeric(val, errors="coerce") or 0.0)
    return f"{int(num):,} kg" if num.is_integer() else f"{num:,.2f} kg"


def render_seccion_aumax(supabase_client):
    st.header("⚙️ Molino Aumax — Caudales en Vivo, Balanzas y Recetas")

    try:
        q_caud = (
            supabase_client.table("aumax_registro_caudales")
            .select("*")
            .order("fecha_captura", desc=True)
            .limit(200)
            .execute()
        )
        df_caud = pd.DataFrame(q_caud.data or [])
    except Exception:
        df_caud = pd.DataFrame()

    q_ext = (
        supabase_client.table("aumax_extraccion_instantanea")
        .select("*")
        .order("fecha_captura", desc=True)
        .limit(10)
        .execute()
    )
    df_ext = pd.DataFrame(q_ext.data or [])

    q_tot = (
        supabase_client.table("aumax_registros_totales")
        .select("*")
        .order("fecha_registro", desc=True)
        .limit(10)
        .execute()
    )
    df_tot = pd.DataFrame(q_tot.data or [])

    try:
        q_corte = (
            supabase_client.table("v_aumax_corte_00hs")
            .select("*")
            .order("fecha_corte", desc=True)
            .limit(365)
            .execute()
        )
        df_corte = pd.DataFrame(q_corte.data or [])
    except Exception:
        df_corte = pd.DataFrame()

    UMBRAL_EXTRACCION_MIN = 72.0
    alertas = []

    if not df_ext.empty:
        ultima_ext = float(pd.to_numeric(df_ext.iloc[0]["extraccion_pct"], errors="coerce") or 0)
    elif not df_caud.empty:
        ultima_ext = float(pd.to_numeric(df_caud.iloc[0].get("extraccion_pct"), errors="coerce") or 0)
    else:
        ultima_ext = None

    if ultima_ext is not None and ultima_ext > 0 and ultima_ext < UMBRAL_EXTRACCION_MIN:
        alertas.append(
            f"📉 **Extracción baja detectada:** {ultima_ext:.2f}% (por debajo del umbral de {UMBRAL_EXTRACCION_MIN:.1f}%)."
        )

    if not df_caud.empty:
        df_caud = df_caud.dropna(subset=["fecha_captura"]).copy()

    if not df_caud.empty:
        df_caud["ing_trg_th"] = pd.to_numeric(df_caud.get("caudal_ing_trg", 0), errors="coerce").fillna(0.0) / 1000.0
        df_caud["c_3x0_th"] = pd.to_numeric(df_caud.get("caudal_3x0", 0), errors="coerce").fillna(0.0) / 1000.0
        df_caud["c_4x0_th"] = pd.to_numeric(df_caud.get("caudal_4x0", 0), errors="coerce").fillna(0.0) / 1000.0
        df_caud["c_semolin_th"] = pd.to_numeric(df_caud.get("caudal_semolin", 0), errors="coerce").fillna(0.0) / 1000.0
        df_caud["c_afrechillo_th"] = pd.to_numeric(df_caud.get("caudal_afrechillo", 0), errors="coerce").fillna(0.0) / 1000.0
        col_tapera = "caudal_tapera" if "caudal_tapera" in df_caud.columns else "caudal_6"
        df_caud["c_tapera_th"] = pd.to_numeric(df_caud.get(col_tapera, 0), errors="coerce").fillna(0.0) / 1000.0

        df_caud["caudal_b1_th"] = (
            df_caud["c_3x0_th"]
            + df_caud["c_4x0_th"]
            + df_caud["c_semolin_th"]
            + df_caud["c_afrechillo_th"]
            + df_caud["c_tapera_th"]
        )

        df_caud["dt"] = pd.to_datetime(df_caud["fecha_captura"], format="ISO8601", utc=True)
        ultima_lectura = df_caud.iloc[0]["dt"].astimezone(TZ_AR)
        minutos_sin_datos = (datetime.now(TZ_AR) - ultima_lectura).total_seconds() / 60.0

        if pd.notna(minutos_sin_datos) and minutos_sin_datos > 20:
            alertas.append(
                f"⏱️ **Sin lecturas recientes de caudales:** última transmisión hace {int(minutos_sin_datos)} min ({ultima_lectura.strftime('%d/%m %H:%M')})."
            )

        if float(df_caud.iloc[0]["ing_trg_th"]) <= 0:
            alertas.append("🛑 **Molino detenido / sin caudal de ingreso de trigo:** Caudal IngTrig en 0.00 t/h.")

    if alertas:
        for msg in alertas:
            st.error(msg)
    else:
        st.success("✅ Operación Aumax normal: molino en marcha con caudal activo y extracción dentro de parámetro.")

    col1, col2, col3, col4 = st.columns(4)
    ext_val = f"{ultima_ext:.2f}%" if ultima_ext is not None else "S/D"
    receta_act = df_tot.iloc[0]["receta_hab"] if not df_tot.empty else "S/D"
    silo_act = f"Silo {df_tot.iloc[0]['silo_hab']}" if not df_tot.empty else "S/D"

    if not df_caud.empty:
        hora_act = pd.to_datetime(df_caud.iloc[0]["fecha_captura"], format="ISO8601", utc=True).astimezone(TZ_AR).strftime("%d/%m %H:%M")
    elif not df_tot.empty:
        hora_act = pd.to_datetime(df_tot.iloc[0]["fecha_registro"], format="ISO8601", utc=True).astimezone(TZ_AR).strftime("%d/%m %H:%M")
    else:
        hora_act = "S/D"

    col1.metric("Extracción Instantánea", ext_val)
    col2.metric("Receta Activa", receta_act)
    col3.metric("Silo Habilitado", silo_act)
    col4.metric("Último Registro Caudales", hora_act)

    st.subheader("🌊 Registro de Caudales Instantáneos (t/h)")
    ult_c = df_caud.iloc[0] if not df_caud.empty else {}
    c_k1, c_k2, c_k3, c_k4, c_k5, c_k6, c_k7 = st.columns(7)

    def fmt_caudal_th(col_name):
        val = pd.to_numeric(ult_c.get(col_name), errors="coerce")
        return f"{float(val):.2f} t/h" if pd.notna(val) else "0.00 t/h"

    c_k1.metric("Caudal IngTrig", fmt_caudal_th("ing_trg_th"))
    c_k2.metric("Caudal B1 (Total)", fmt_caudal_th("caudal_b1_th"))
    c_k3.metric("Caudal 3x0", fmt_caudal_th("c_3x0_th"))
    c_k4.metric("Caudal 4x0", fmt_caudal_th("c_4x0_th"))
    c_k5.metric("Caudal Semolín", fmt_caudal_th("c_semolin_th"))
    c_k6.metric("Caudal Afrechillo", fmt_caudal_th("c_afrechillo_th"))
    c_k7.metric("Caudal Tapera", fmt_caudal_th("c_tapera_th"))

    if not df_caud.empty:
        df_caud_plot = df_caud.copy()
        df_caud_plot["hora_ar"] = pd.to_datetime(df_caud_plot["fecha_captura"], format="ISO8601", utc=True).dt.tz_convert(TZ_AR)
        df_caud_plot = df_caud_plot.sort_values("hora_ar")

        fig_caud = go.Figure()
        fig_caud.add_trace(
            go.Scatter(
                x=df_caud_plot["hora_ar"],
                y=df_caud_plot["caudal_b1_th"],
                name="Caudal B1 (Suma)",
                mode="lines",
                line=dict(color="#F59E0B", width=3),
            )
        )
        fig_caud.add_trace(go.Scatter(x=df_caud_plot["hora_ar"], y=df_caud_plot["c_3x0_th"], name="3x0"))
        fig_caud.add_trace(go.Scatter(x=df_caud_plot["hora_ar"], y=df_caud_plot["c_4x0_th"], name="4x0"))
        fig_caud.add_trace(go.Scatter(x=df_caud_plot["hora_ar"], y=df_caud_plot["c_semolin_th"], name="Semolín"))
        fig_caud.add_trace(go.Scatter(x=df_caud_plot["hora_ar"], y=df_caud_plot["c_afrechillo_th"], name="Afrechillo"))
        fig_caud.add_trace(go.Scatter(x=df_caud_plot["hora_ar"], y=df_caud_plot["c_tapera_th"], name="Tapera"))

        fig_caud.update_layout(
            title="Curva de Caudales en Tiempo Real (t/h)",
            xaxis_title="Hora (Planta)",
            yaxis=dict(title="Caudal (t/h)", range=[0, 10], dtick=2),
            legend=dict(orientation="h", y=1.12),
            height=310,
        )
        st.plotly_chart(fig_caud, width="stretch")

    st.divider()

    st.subheader("🕛 Corte Diario 00:00 hs")
    ultima_fecha_finalizada = None
    hoy_ar_str = datetime.now(TZ_AR).strftime("%Y-%m-%d")

    if not df_corte.empty:
        df_corte_disp = df_corte.copy()
        df_corte_disp["fecha_corte"] = df_corte_disp["fecha_corte"].astype(str)
        if "kg_dia_semolin" not in df_corte_disp.columns:
            col_sem_alt = next(
                (c for c in ["kg_dia_balanza5", "kg_dia_semolin_b5", "kg_semolin"] if c in df_corte_disp.columns),
                None,
            )
            df_corte_disp["kg_dia_semolin"] = (
                pd.to_numeric(df_corte_disp[col_sem_alt], errors="coerce").fillna(0) if col_sem_alt else 0
            )

        fechas_guardadas = sorted(df_corte_disp["fecha_corte"].dropna().unique().tolist(), reverse=True)
        fechas_finalizadas = [f for f in fechas_guardadas if f < hoy_ar_str]
        ultima_fecha_finalizada = fechas_finalizadas[0] if fechas_finalizadas else fechas_guardadas[0]

        fecha_defecto_corte = datetime.strptime(ultima_fecha_finalizada, "%Y-%m-%d").date()
        fecha_sel_corte_dt = st.date_input(
            "Seleccionar fecha de corte (00:00 hs)",
            value=fecha_defecto_corte,
            key="calendario_corte_00hs",
        )
        fecha_sel_corte = fecha_sel_corte_dt.isoformat()

        df_corte_filtrado = df_corte_disp[df_corte_disp["fecha_corte"] == fecha_sel_corte].copy()

        cols_c = [
            "fecha_corte",
            "receta_hab",
            "kg_dia_trigo",
            "kg_dia_3x0",
            "kg_dia_4x0",
            "kg_dia_semolin",
            "kg_dia_afrechillo",
        ]
        cols_ok = [c for c in cols_c if c in df_corte_filtrado.columns]

        if not df_corte_filtrado.empty:
            for col_kg in ["kg_dia_trigo", "kg_dia_3x0", "kg_dia_4x0", "kg_dia_semolin", "kg_dia_afrechillo"]:
                if col_kg in df_corte_filtrado.columns:
                    df_corte_filtrado[col_kg] = (
                        pd.to_numeric(df_corte_filtrado[col_kg], errors="coerce").fillna(0).round(0).astype(int)
                    )

            st.dataframe(
                df_corte_filtrado[cols_ok],
                width="stretch",
                hide_index=True,
                column_config={
                    "fecha_corte": "Fecha Corte",
                    "receta_hab": "Receta Habilitada",
                    "kg_dia_trigo": st.column_config.NumberColumn("Trigo (kg)", format="%d"),
                    "kg_dia_3x0": st.column_config.NumberColumn("3x0 (kg)", format="%d"),
                    "kg_dia_4x0": st.column_config.NumberColumn("4x0 (kg)", format="%d"),
                    "kg_dia_semolin": st.column_config.NumberColumn("Semolín B5 (kg)", format="%d"),
                    "kg_dia_afrechillo": st.column_config.NumberColumn("Afrechillo (kg)", format="%d"),
                },
            )
        else:
            st.info(f"Sin corte registrado para el {fecha_sel_corte_dt.strftime('%d/%m/%Y')}.")
    else:
        st.info("Sin cortes registrados.")

    st.divider()
    render_historial_trasilado_envasado(supabase_client, fecha_defecto_iso=ultima_fecha_finalizada)


def render_formulario_carga_manual(supabase_client):
    st.subheader("📝 Carga Manual Diaria (Lecturas de Totalizadores y Subproductos)")

    fecha_carga = st.date_input("Fecha del parte diario", value=datetime.now(TZ_AR).date(), key="fecha_carga_manual")
    fecha_iso = fecha_carga.isoformat()

    datos_previos = {}
    try:
        res_prev = supabase_client.table("produccion_cargas_manuales").select("*").eq("fecha", fecha_iso).execute()
        if res_prev.data:
            datos_previos = res_prev.data[0]
            st.info(f"ℹ️ Ya existe registro para el {fecha_carga.strftime('%d/%m/%Y')}. Puedes editarlo.")
    except Exception as e:
        st.warning(f"No se pudo consultar registros previos: {e}")

    with st.form("form_produccion_manual"):
        st.caption("🔢 Lecturas de Totalizadores al Cierre del Día (se resta automáticamente el día anterior)")
        t1, t2, t3, t4 = st.columns(4)
        with t1:
            tot_bza_tl = st.number_input("Totalizador bza TL (Trigo Limpio)", min_value=0.0, step=100.0, format="%.1f", value=float(datos_previos.get("tot_bza_tl") or 0.0))
        with t2:
            tot_litros_agua = st.number_input("Totalizador Adición de Agua (Litros)", min_value=0.0, step=10.0, format="%.1f", value=float(datos_previos.get("tot_litros_agua") or 0.0))
        with t3:
            tot_bza_b1 = st.number_input("Totalizador Balanza B1 (Trigo A)", min_value=0.0, step=100.0, format="%.1f", value=float(datos_previos.get("tot_bza_b1") or 0.0))
        with t4:
            tot_embolse = st.number_input("Totalizador Balanza Embolse", min_value=0.0, step=100.0, format="%.1f", value=float(datos_previos.get("tot_embolse") or 0.0))

        st.caption("📦 Kilos Netos del Día (Subproductos Manuales, Desglose y Horas de Marcha)")
        m1, m2, m3, m4 = st.columns(4)
        with m1:
            kg_semita = st.number_input("Semita - sta (kg)", min_value=0.0, step=10.0, format="%.1f", value=float(datos_previos.get("kg_semita") or 0.0))
            kg_tp = st.number_input("KG TP (kg)", min_value=0.0, step=10.0, format="%.1f", value=float(datos_previos.get("kg_tp") or 0.0))
        with m2:
            kg_salvado_grueso = st.number_input("Salvado Grueso - AF/Sdo gr (kg)", min_value=0.0, step=10.0, format="%.1f", value=float(datos_previos.get("kg_salvado_grueso") or 0.0))
            kg_pasta = st.number_input("3/0 Pasta (kg)", min_value=0.0, step=10.0, format="%.1f", value=float(datos_previos.get("kg_pasta") or 0.0))
        with m3:
            kg_salvado_fino = st.number_input("Salvado Fino - af f (kg)", min_value=0.0, step=10.0, format="%.1f", value=float(datos_previos.get("kg_salvado_fino") or 0.0))
            kg_pan = st.number_input("3/0 Pan (kg)", min_value=0.0, step=10.0, format="%.1f", value=float(datos_previos.get("kg_pan") or 0.0))
        with m4:
            horas_marcha = st.number_input("Horas de Marcha (hs)", min_value=0.0, max_value=24.0, step=0.25, format="%.2f", value=float(datos_previos.get("horas_marcha") or 24.0))
            observaciones = st.text_input("Observaciones (opcional)", value=str(datos_previos.get("observaciones") or ""))

        if st.form_submit_button("💾 Guardar Carga Manual", type="primary"):
            payload = {
                "fecha": fecha_iso,
                "tot_bza_tl": tot_bza_tl,
                "tot_litros_agua": tot_litros_agua,
                "tot_bza_b1": tot_bza_b1,
                "tot_embolse": tot_embolse,
                "kg_tp": kg_tp,
                "kg_pasta": kg_pasta,
                "kg_pan": kg_pan,
                "kg_semita": kg_semita,
                "kg_salvado_grueso": kg_salvado_grueso,
                "kg_salvado_fino": kg_salvado_fino,
                "horas_marcha": horas_marcha,
                "observaciones": observaciones.strip() if observaciones else None,
                "actualizado_en": datetime.now(TZ_AR).isoformat(),
            }
            try:
                supabase_client.table("produccion_cargas_manuales").upsert(payload).execute()
                st.success(f"✅ Registro guardado para el {fecha_carga.strftime('%d/%m/%Y')}.")
                st.rerun()
            except Exception as e:
                st.error(f"❌ Error al guardar en Supabase: {e}")

    st.subheader("📋 Consolidado Diario: Hoja A y B (Últimos 2 días)")
    try:
        res_vista = supabase_client.table("vw_produccion_diaria").select("*").order("fecha", desc=True).limit(2).execute()
        df_consolidado = pd.DataFrame(res_vista.data or [])
        if not df_consolidado.empty:
            df_mostrar = df_consolidado.rename(
                columns={
                    "fecha": "Fecha",
                    "bza_ts": "bza TS",
                    "bza_tl": "bza TL",
                    "litros_agua": "Litros",
                    "kg_basura": "Basura",
                    "pct_basura": "% Bas.",
                    "bza_b1": "bza B1",
                    "bza_3_0": "bza 3/0",
                    "pasta": "Pasta",
                    "pan": "Pan",
                    "bza_4_0": "bza 4/0",
                    "kg_tp": "KG TP",
                    "slin": "Semolín",
                    "bza_af": "bza Af",
                    "sta": "Semita",
                    "af_sdo_gr": "Sdo Gr",
                    "af_f": "af f",
                    "total_subproductos": "Tot. Subpr.",
                    "total_molido": "Tot. Molido",
                    "pct_extraccion": "% EXT.",
                    "horas_marcha": "Hs",
                    "molienda_x_hora": "Mol/h",
                    "oee_pct": "OEE %",
                    "trigo_a": "Trigo A",
                    "trigo_b": "Trigo B",
                    "pellets": "Pellets",
                    "envasado": "Envasado",
                }
            )
            st.dataframe(df_mostrar, hide_index=True, width="stretch", height=110)
        else:
            st.info("Sin filas consolidadas en `vw_produccion_diaria`.")
    except Exception as e:
        st.error(f"Error al leer la vista consolidada: {e}")


st.title("🌾 Dashboard de Producción - Molino de Trigo")

if st.sidebar.button("🔄 Actualizar Datos", width="stretch"):
    st.cache_resource.clear()
    st.rerun()

try:
    df_cabecera, df_productos, df_paradas, df_acopio, df_sem, df_lab, df_ev = cargar_datos()

    tab_diario, tab_acopio, tab_semanal, tab_aumax = st.tabs([
        "🏭 Producción Diaria & Turnos",
        "🌾 Stock Planta Acopio (Silos)",
        "📊 Gestión Semanal (Sáb–Vie · Sin Envasado)",
        "⚙️ Molino Aumax (Balanzas & Recetas)",
    ])

    with tab_diario:
        if not df_cabecera.empty:
            df_cabecera = df_cabecera[df_cabecera["fecha"] >= "2026-11-10"].copy()

        if df_cabecera.empty:
            st.warning("No hay registros cargados en la base de datos.")
        else:
            st.sidebar.header("Filtros Producción Diaria")
            fechas_disp = sorted(df_cabecera["fecha"].dropna().unique().tolist(), reverse=True)
            fecha_sel = st.sidebar.selectbox("Seleccionar Fecha", fechas_disp)
            df_fecha = df_cabecera[df_cabecera["fecha"] == fecha_sel].copy()

            orden_turnos = {"MAÑANA": 1, "MANANA": 1, "TARDE": 2, "NOCHE": 3}
            df_fecha["orden"] = df_fecha["turno"].str.upper().str.strip().map(orden_turnos).fillna(99)
            df_fecha = df_fecha.sort_values(by=["orden", "id"])
            df_fecha["hs_netas_efectivas"] = df_fecha.apply(obtener_horas_netas_str, axis=1)

            st.header(f"📅 Resumen Consolidado del Día ({fecha_sel})")
            cant_turnos = len(df_fecha)
            kgs_dia = pd.to_numeric(df_fecha["kgs_totales_producidos"], errors="coerce").fillna(0).sum()
            kgs_dia_str = fmt_kg(kgs_dia)

            ext_series = pd.to_numeric(df_fecha["porcentaje_extraccion"], errors="coerce").fillna(0)
            ext_prom_dia = ext_series.apply(lambda x: x * 100 if x <= 1 else x).mean() if not ext_series.empty else 0.0
            horas_dia = df_fecha["hs_netas_efectivas"].apply(parsear_horas_a_decimal).sum()

            k1, k2, k3, k4 = st.columns(4)
            k1.metric("Turnos Cargados", f"{cant_turnos} / 3")
            k2.metric("Producción Total del Día", kgs_dia_str)
            k3.metric("% Extracción Promedio", f"{ext_prom_dia:.2f}%")
            k4.metric("Horas Marcha Netas (Día)", f"{horas_dia:.2f} hs")

            ids_dia = df_fecha["id"].tolist()
            df_prod_dia = df_productos[df_productos["registro_id"].isin(ids_dia)].copy() if not df_productos.empty else pd.DataFrame()

            col_res_izq, col_res_der = st.columns(2)
            with col_res_izq:
                st.subheader("⏱️ Comparativa por Turno")
                df_t = df_fecha[["turno", "responsable", "hs_netas_efectivas", "kgs_totales_producidos", "porcentaje_extraccion"]].copy()
                df_t["kgs_totales_producidos"] = df_t["kgs_totales_producidos"].apply(fmt_kg)
                df_t["porcentaje_extraccion"] = df_t["porcentaje_extraccion"].apply(
                    lambda x: f"{float(x)*100:.2f}%" if pd.notna(x) and float(x) <= 1 else f"{float(pd.to_numeric(x, errors='coerce') or 0):.2f}%"
                )
                df_t.columns = ["Turno", "Responsable", "Hs. Marcha Netas", "Kgs Producidos", "% Extracción"]
                st.dataframe(df_t, hide_index=True, width="stretch")

            with col_res_der:
                st.subheader("📦 Acumulado por Producto en el Día (Kg)")
                if not df_prod_dia.empty:
                    df_acum = df_prod_dia.groupby("producto", as_index=False)["cantidad_kg"].sum()
                    fig_d = px.bar(df_acum, x="producto", y="cantidad_kg", text="cantidad_kg", color="producto")
                    fig_d.update_traces(texttemplate="%{text:,.0f} kg", textposition="outside")
                    fig_d.update_layout(showlegend=False)
                    st.plotly_chart(fig_d, width="stretch")
                else:
                    st.info("Sin desglose de productos acumulado para este día.")

            st.markdown("---")
            turno_sel = st.sidebar.selectbox("Seleccionar Turno (Detalle)", df_fecha["turno"].unique().tolist())
            st.header(f"🔍 Detalle del Turno: {turno_sel}")

            reg = df_fecha[df_fecha["turno"] == turno_sel].iloc[0]
            reg_id = reg["id"]
            kgs_str = fmt_kg(reg.get("kgs_totales_producidos"))
            ext_v = float(pd.to_numeric(reg.get("porcentaje_extraccion"), errors="coerce") or 0)
            ext_s = f"{ext_v * 100:.2f}%" if ext_v <= 1 else f"{ext_v:.2f}%"

            c1, c2, c3, c4, c5 = st.columns(5)
            c1.metric("Responsable", reg.get("responsable", "N/A"))
            c2.metric("Turno", reg.get("turno", "N/A"))
            c3.metric("Hs. Marcha Netas", obtener_horas_netas_str(reg))
            c4.metric("Kgs Totales", kgs_str)
            c5.metric("% Extracción", ext_s)

            df_p_act = df_productos[df_productos["registro_id"] == reg_id].copy() if not df_productos.empty else pd.DataFrame()
            col_l, col_r = st.columns(2)
            with col_l:
                st.subheader("📦 Producción del Turno (Kg)")
                if not df_p_act.empty:
                    fig_b = px.bar(df_p_act, x="producto", y="cantidad_kg", text="cantidad_kg", color="producto")
                    fig_b.update_traces(texttemplate="%{text:,.0f} kg", textposition="outside")
                    st.plotly_chart(fig_b, width="stretch")
                else:
                    st.info("No hay desglose de productos para este turno.")
            with col_r:
                st.subheader("📊 Distribución Porcentual (%)")
                if not df_p_act.empty:
                    fig_t = px.pie(df_p_act, names="producto", values="porcentaje", hole=0.4)
                    st.plotly_chart(fig_t, width="stretch")
                else:
                    st.info("No hay porcentajes registrados para este turno.")

            st.subheader(f"⏱️ Registro de Paradas - Turno {turno_sel}")
            if not df_paradas.empty and "registro_id" in df_paradas.columns:
                df_par_act = df_paradas[df_paradas["registro_id"] == reg_id]
                if not df_par_act.empty:
                    st.dataframe(df_par_act[["motivo", "detalle", "horas_parada"]], hide_index=True, width="stretch")
                else:
                    st.success("No se registraron paradas de planta en este turno.")
            else:
                st.success("No se registraron paradas de planta en este turno.")

    with tab_acopio:
        if df_acopio.empty:
            st.info("Aún no hay registros de stock de acopio sincronizados en Supabase.")
        else:
            df_acopio["toneladas"] = pd.to_numeric(df_acopio["toneladas"], errors="coerce").fillna(0.0)
            df_acopio["corte"] = df_acopio["fecha"].astype(str) + " " + df_acopio["hora"].astype(str)
            corte_sel = st.selectbox("Seleccionar Corte de Inventario", sorted(df_acopio["corte"].unique().tolist(), reverse=True))
            df_corte = df_acopio[df_acopio["corte"] == corte_sel].sort_values(by=["grano", "silo"]).copy()

            total_tn = df_corte["toneladas"].sum()
            trigo_tn = df_corte[df_corte["grano"].str.contains("TRIGO", na=False)]["toneladas"].sum()
            maiz_tn = df_corte[df_corte["grano"].str.contains("MAIZ|MAÍZ", na=False)]["toneladas"].sum()
            silos_act = len(df_corte[df_corte["toneladas"] > 0])

            a1, a2, a3, a4 = st.columns(4)
            a1.metric("Stock Total Acopio", f"{total_tn:,.2f} t")
            a2.metric("Total Trigo", f"{trigo_tn:,.2f} t")
            a3.metric("Total Maíz", f"{maiz_tn:,.2f} t")
            a4.metric("Silos con Existencia", f"{silos_act} / {len(df_corte)}")

            col_ai, col_ad = st.columns([1.4, 1])
            with col_ai:
                fig_s = px.bar(df_corte, x="silo", y="toneladas", color="grano", text="toneladas")
                fig_s.update_traces(texttemplate="%{text:,.1f} t", textposition="outside")
                st.plotly_chart(fig_s, width="stretch")
            with col_ad:
                df_g = df_corte.groupby("grano", as_index=False)["toneladas"].sum()
                st.plotly_chart(px.pie(df_g, names="grano", values="toneladas", hole=0.4), width="stretch")

    with tab_semanal:
        render_gestion_semanal()

    with tab_aumax:
        render_seccion_aumax(supabase)
        st.divider()
        render_formulario_carga_manual(supabase)

except Exception as e:
    st.exception(e)
