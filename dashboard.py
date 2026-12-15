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
DIAS_RETENCION_FOTOS = 15

PRODUCTOS_OPCIONES = [
    "",
    "pan",
    "pasta",
    "semolin",
    "4/0",
    "Tapera",
    "Entera",
]

ORIGENES_OPCIONES = [
    "",
    "silo 1",
    "silo 2",
    "silo 3",
    "silo 4",
    "silo 5",
    "silo 6",
    "silo 7",
]

DESTINOS_OPCIONES = [
    "",
    "silo de envase 1 pan",
    "silo de envase 2 pan",
    "silo de envase 1 pasta",
    "silo de envase 2 pasta",
    "envasadora",
    "premezcla",
]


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


def _normalizar_opcion(valor: str, opciones: list[str]) -> str:
    limpio = (valor or "").strip().lower()
    if not limpio:
        return ""
    for op in opciones:
        if op and op.lower() == limpio:
            return op
    for op in opciones:
        if op and (limpio in op.lower() or op.lower() in limpio):
            return op
    return ""


def analizar_foto_scada_actividad(image_bytes: bytes, mime_type: str = "image/jpeg") -> dict:
    """Analiza la foto del SCADA y devuelve actividad, origen, destino y producto."""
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
        "Determiná si la cadena corresponde a 'Trasilado' o 'Envasado'. "
        "Si es posible, mapeá los valores a estas listas exactas:\n"
        "- productos: ['pan', 'pasta', 'semolin', '4/0', 'Tapera', 'Entera']\n"
        "- origenes: ['silo 1', 'silo 2', 'silo 3', 'silo 4', 'silo 5', 'silo 6', 'silo 7']\n"
        "- destinos: ['silo de envase 1 pan', 'silo de envase 2 pan', 'silo de envase 1 pasta', 'silo de envase 2 pasta', 'envasadora', 'premezcla']\n"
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

    prod_detectado = _normalizar_opcion(
        str(data.get("producto_destino") or data.get("producto_origen") or ""),
        PRODUCTOS_OPCIONES,
    )
    orig_detectado = _normalizar_opcion(
        str(data.get("origen_detectado") or ""),
        ORIGENES_OPCIONES,
    )
    dest_detectado = _normalizar_opcion(
        str(data.get("destino_detectado") or ""),
        DESTINOS_OPCIONES,
    )

    return {
        "actividad": act,
        "cadena": str(data.get("cadena") or ""),
        "origen_detectado": orig_detectado,
        "destino_detectado": dest_detectado,
        "producto_origen": prod_detectado,
        "producto_destino": prod_detectado,
    }


def _subir_foto_storage(supabase_client, img_bytes: bytes, mime_type: str, ahora_ar: datetime) -> str:
    """Sube la foto al bucket 'fotos-scada' y devuelve su ruta (foto_path)."""
    ext = "png" if "png" in (mime_type or "").lower() else "jpg"
    path = f"scada/{ahora_ar.strftime('%Y-%m-%d')}/{ahora_ar.strftime('%Y%m%d%H%M%S%f')}.{ext}"
    supabase_client.storage.from_("fotos-scada").upload(
        path,
        img_bytes,
        file_options={"content-type": mime_type or "image/jpeg", "upsert": "true"},
    )
    return path


def _obtener_imagen_evento(supabase_client, fila: pd.Series):
    """Devuelve bytes o URL de imagen desde session_state o desde Supabase Storage (foto_path)."""
    ev_id = str(fila.get("id") or "")
    fotos_mem = st.session_state.setdefault("fotos_pendientes_mem", {})
    if ev_id and ev_id in fotos_mem:
        return fotos_mem[ev_id]

    foto_path = str(fila.get("foto_path") or "").strip()
    if not foto_path:
        return None

    try:
        img_bytes = supabase_client.storage.from_("fotos-scada").download(foto_path)
        if ev_id:
            fotos_mem[ev_id] = img_bytes
        return img_bytes
    except Exception:
        return supabase_client.storage.from_("fotos-scada").get_public_url(foto_path)


def limpiar_fotos_antiguas(supabase_client, dias: int = DIAS_RETENCION_FOTOS):
    """Elimina de 'fotos-scada' las fotos con más de 'dias' de antigüedad y limpia foto_path."""
    if st.session_state.get("limpieza_fotos_ejecutada"):
        return
    st.session_state["limpieza_fotos_ejecutada"] = True

    limite_iso = (datetime.now(TZ_AR) - timedelta(days=dias)).isoformat()
    try:
        res = (
            supabase_client.table("eventos_transilado_envasado")
            .select("id, foto_path, fecha_hora_evento")
            .not_.is_("foto_path", "null")
            .lt("fecha_hora_evento", limite_iso)
            .limit(100)
            .execute()
        )
        for fila in res.data or []:
            ruta = str(fila.get("foto_path") or "").strip()
            ev_id = fila.get("id")
            if not ruta:
                continue
            try:
                supabase_client.storage.from_("fotos-scada").remove([ruta])
            except Exception:
                continue
            if ev_id is not None:
                supabase_client.table("eventos_transilado_envasado").update(
                    {"foto_path": None}
                ).eq("id", ev_id).execute()
                st.session_state.get("fotos_pendientes_mem", {}).pop(str(ev_id), None)
    except Exception:
        pass


def render_vista_solo_operario_foto(supabase_client):
    """Vista rápida para operarios: toma o sube foto, indica acción y registra fecha/hora como pendiente."""
    st.markdown("### 📸 Carga de Foto — Trasilado / Envasado")
    st.caption("Tomá o subí la foto, indicá la acción y guardá. El detalle se completa luego desde el dashboard.")

    col_sub, col_cam = st.columns(2)
    with col_sub:
        foto_archivo = st.file_uploader(
            "Subir foto de pantalla",
            type=["jpg", "jpeg", "png"],
            key="foto_operario_solo",
        )
    with col_cam:
        foto_camara = st.camera_input("O tomar foto ahora", key="camara_operario_solo")

    foto = foto_camara if foto_camara is not None else foto_archivo

    if foto is not None:
        img_bytes = foto.getvalue()
        st.image(img_bytes, caption="Foto lista para registrar", width="stretch")

        with st.form("form_foto_rapida_operario"):
            actividad = st.selectbox("Acción", ["Trasilado", "Envasado"], index=0)
            enviar = st.form_submit_button("✅ Registrar Foto (Pendiente de Detalle)", type="primary")

            if enviar:
                ahora_ar = datetime.now(TZ_AR)
                mime_foto = foto.type or "image/jpeg"
                try:
                    foto_path = _subir_foto_storage(supabase_client, img_bytes, mime_foto, ahora_ar)
                    payload = {
                        "fecha_hora_evento": ahora_ar.isoformat(),
                        "actividad": actividad,
                        "cadena": f"Pendiente ({actividad})",
                        "origen_detectado": None,
                        "destino_detectado": None,
                        "producto_origen": None,
                        "producto_destino": None,
                        "origen_registro": "app_foto_pendiente",
                        "foto_path": foto_path,
                    }
                    res_ins = supabase_client.table("eventos_transilado_envasado").insert(payload).execute()
                    ev_id = None
                    if res_ins.data and isinstance(res_ins.data, list) and "id" in res_ins.data[0]:
                        ev_id = str(res_ins.data[0]["id"])
                    fotos_mem = st.session_state.setdefault("fotos_pendientes_mem", {})
                    if ev_id:
                        fotos_mem[ev_id] = img_bytes

                    st.session_state["ultimo_envio_operario"] = {
                        "hora": ahora_ar.strftime("%d/%m/%Y %H:%M"),
                        "actividad": actividad,
                    }
                    st.success(f"✅ Foto registrada como **{actividad}** pendiente ({ahora_ar.strftime('%H:%M')} hs).")
                except Exception as e:
                    st.error(f"❌ Error al guardar foto o registro en Supabase: {e}")

    ultimo = st.session_state.get("ultimo_envio_operario")
    if ultimo:
        st.info(f"Último envío: **{ultimo['actividad']}** — {ultimo['hora']} hs (estado: pendiente de detalle)")


def _es_evento_pendiente(row: pd.Series) -> bool:
    via = str(row.get("origen_registro") or "").strip().lower()
    if "pendiente" in via:
        return True
    sin_orig = pd.isna(row.get("origen_detectado")) or str(row.get("origen_detectado") or "").strip() == ""
    sin_dest = pd.isna(row.get("destino_detectado")) or str(row.get("destino_detectado") or "").strip() == ""
    sin_prod = pd.isna(row.get("producto_destino")) or str(row.get("producto_destino") or "").strip() == ""
    return sin_orig and sin_dest and sin_prod


def _clasificar_receta_aumax(receta_val) -> str:
    """Clasifica una receta de Aumax como 'pan', 'pasta' o 'otro' (prioridad Aumax)."""
    texto = str(receta_val or "").strip().upper()
    if not texto or texto == "0" or texto == "NONE" or texto == "NAN":
        return "otro"
    if texto.startswith("H_PAN") or "_PAN_" in texto or texto.endswith("_PAN"):
        return "pan"
    if texto.startswith("H_PASTA") or "_PASTA_" in texto or texto.endswith("_PASTA"):
        return "pasta"
    return "otro"


def calcular_desglose_3x0_por_fecha(
    supabase_client,
    fechas_iso: list[str],
) -> tuple[dict[str, dict[str, float]], pd.DataFrame]:
    """
    Calcula por fecha (inicio_sab / fecha_corte) los kilos de balanza 3/0 para 'pan' y 'pasta'
    priorizando siempre los tramos de public.aumax_diferencia_receta (receta_anterior -> diff_blz_3x0).
    También devuelve el DataFrame de tramos consultados para control/cruce con operarios.
    """
    resumen = {
        f: {
            "pan_3x0": 0.0,
            "pasta_3x0": 0.0,
            "otro_3x0": 0.0,
            "tramos_total": 0,
            "tramos_sin_receta": 0,
        }
        for f in fechas_iso
    }

    if not fechas_iso:
        return resumen, pd.DataFrame()

    fechas_unicas = sorted(set(str(f) for f in fechas_iso if f))
    fecha_min = min(fechas_unicas)
    fecha_max = max(fechas_unicas)

    try:
        q_dif = (
            supabase_client.table("aumax_diferencia_receta")
            .select(
                "inicio_sab, fecha_evento_anterior, fecha_evento_actual, "
                "receta_anterior, receta_actual, silo_anterior, silo_actual, diff_blz_3x0"
            )
            .gte("inicio_sab", fecha_min)
            .lte("inicio_sab", fecha_max)
            .order("fecha_evento_anterior", desc=False)
            .limit(2000)
            .execute()
        )
        df_dif = pd.DataFrame(q_dif.data or [])
    except Exception:
        df_dif = pd.DataFrame()

    if df_dif.empty:
        return resumen, df_dif

    df_dif["inicio_sab_str"] = df_dif["inicio_sab"].astype(str)
    df_dif["diff_blz_3x0_num"] = pd.to_numeric(df_dif.get("diff_blz_3x0", 0), errors="coerce").fillna(0.0)
    df_dif["tipo_aumax"] = df_dif["receta_anterior"].apply(_clasificar_receta_aumax)

    for fecha_str, grupo in df_dif.groupby("inicio_sab_str"):
        if fecha_str not in resumen:
            resumen[fecha_str] = {
                "pan_3x0": 0.0,
                "pasta_3x0": 0.0,
                "otro_3x0": 0.0,
                "tramos_total": 0,
                "tramos_sin_receta": 0,
            }
        pan_kg = float(grupo.loc[grupo["tipo_aumax"] == "pan", "diff_blz_3x0_num"].sum())
        pasta_kg = float(grupo.loc[grupo["tipo_aumax"] == "pasta", "diff_blz_3x0_num"].sum())
        otro_kg = float(grupo.loc[grupo["tipo_aumax"] == "otro", "diff_blz_3x0_num"].sum())
        sin_rec = int((grupo["tipo_aumax"] == "otro").sum())

        resumen[fecha_str]["pan_3x0"] = pan_kg
        resumen[fecha_str]["pasta_3x0"] = pasta_kg
        resumen[fecha_str]["otro_3x0"] = otro_kg
        resumen[fecha_str]["tramos_total"] = int(len(grupo))
        resumen[fecha_str]["tramos_sin_receta"] = sin_rec

    return resumen, df_dif


def render_control_cruce_operarios(supabase_client, fecha_iso: str, df_tramos_dia: pd.DataFrame, resumen_dia: dict):
    """Muestra cruce de control con eventos de operarios y cargas manuales sin pisar la prioridad Aumax."""
    with st.expander("🔎 Control y Cruce con Operarios / Balanza 3x0 (Prioridad Aumax)", expanded=False):
        pan_aumax = resumen_dia.get("pan_3x0", 0.0)
        pasta_aumax = resumen_dia.get("pasta_3x0", 0.0)
        otro_aumax = resumen_dia.get("otro_3x0", 0.0)
        tramos_tot = resumen_dia.get("tramos_total", 0)
        tramos_sin_rec = resumen_dia.get("tramos_sin_receta", 0)

        st.caption(
            f"Tramos Aumax en la fecha: **{tramos_tot}** "
            f"(sin receta explícita / '0': **{tramos_sin_rec}**, kg en tramos 'otro': **{fmt_kg(otro_aumax)}**)."
        )

        # Eventos de operarios en el día
        prods_ev = []
        try:
            inicio_dia_ar = datetime.strptime(f"{fecha_iso} 00:00:00", "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ_AR)
            fin_dia_ar = inicio_dia_ar + timedelta(days=1)
            res_ev = (
                supabase_client.table("eventos_transilado_envasado")
                .select("fecha_hora_evento, actividad, producto_destino, origen_detectado, destino_detectado, origen_registro")
                .gte("fecha_hora_evento", inicio_dia_ar.isoformat())
                .lt("fecha_hora_evento", fin_dia_ar.isoformat())
                .order("fecha_hora_evento", desc=False)
                .execute()
            )
            df_ev_dia = pd.DataFrame(res_ev.data or [])
            if not df_ev_dia.empty and "producto_destino" in df_ev_dia.columns:
                prods_ev = sorted(
                    [
                        str(p).strip()
                        for p in df_ev_dia["producto_destino"].dropna().unique().tolist()
                        if str(p).strip()
                    ]
                )
        except Exception:
            df_ev_dia = pd.DataFrame()

        # Carga manual del día (si existe)
        kg_pan_man = 0.0
        kg_pasta_man = 0.0
        try:
            res_man = (
                supabase_client.table("produccion_cargas_manuales")
                .select("kg_pan, kg_pasta")
                .eq("fecha", fecha_iso)
                .limit(1)
                .execute()
            )
            if res_man.data:
                kg_pan_man = float(pd.to_numeric(res_man.data[0].get("kg_pan"), errors="coerce") or 0.0)
                kg_pasta_man = float(pd.to_numeric(res_man.data[0].get("kg_pasta"), errors="coerce") or 0.0)
        except Exception:
            pass

        c_c1, c_c2, c_c3 = st.columns(3)
        c_c1.metric("Aumax 3/0 Pan vs Carga Manual", f"{int(round(pan_aumax)):,} kg", f"Manual: {int(round(kg_pan_man)):,} kg")
        c_c2.metric("Aumax 3/0 Pasta vs Carga Manual", f"{int(round(pasta_aumax)):,} kg", f"Manual: {int(round(kg_pasta_man)):,} kg")
        c_c3.metric("Productos Registrados Operario", ", ".join(prods_ev) if prods_ev else "Sin eventos")

        if not df_tramos_dia.empty:
            df_t_ver = df_tramos_dia[df_tramos_dia["inicio_sab_str"] == fecha_iso].copy()
            if not df_t_ver.empty:
                df_t_ver["diff_blz_3x0_num"] = df_t_ver["diff_blz_3x0_num"].round(0).astype(int)
                cols_t = [
                    c
                    for c in [
                        "fecha_evento_anterior",
                        "fecha_evento_actual",
                        "receta_anterior",
                        "receta_actual",
                        "tipo_aumax",
                        "diff_blz_3x0_num",
                    ]
                    if c in df_t_ver.columns
                ]
                st.dataframe(
                    df_t_ver[cols_t],
                    width="stretch",
                    hide_index=True,
                    column_config={
                        "fecha_evento_anterior": "Inicio Tramo",
                        "fecha_evento_actual": "Fin Tramo",
                        "receta_anterior": "Receta Tramo",
                        "receta_actual": "Receta Siguiente",
                        "tipo_aumax": "Clasificación Aumax",
                        "diff_blz_3x0_num": st.column_config.NumberColumn("3x0 Tramo (kg)", format="%d"),
                    },
                )


def render_historial_trasilado_envasado(supabase_client, fecha_defecto_iso: str | None = None):
    """Gestiona actividades pendientes (con producto, origen y destino) y muestra el historial por día."""
    st.subheader("🔄 Trasilados y Envasados — Actividades Pendientes e Historial")

    try:
        res = (
            supabase_client.table("eventos_transilado_envasado")
            .select("*")
            .order("fecha_hora_evento", desc=True)
            .limit(300)
            .execute()
        )
        df_ev = pd.DataFrame(res.data or [])
    except Exception as e:
        st.error(f"Error al consultar trasilados/envasados: {e}")
        return

    if df_ev.empty:
        st.info("Aún no hay registros de trasilado o envasado.")
        return

    dt_ar = pd.to_datetime(df_ev["fecha_hora_evento"], format="ISO8601", utc=True).dt.tz_convert(TZ_AR)
    df_ev["fecha_dia"] = dt_ar.dt.strftime("%Y-%m-%d")
    df_ev["fecha_hora_fmt"] = dt_ar.dt.strftime("%d/%m/%Y %H:%M")

    df_pend = df_ev[df_ev.apply(_es_evento_pendiente, axis=1)].copy()
    fotos_mem = st.session_state.setdefault("fotos_pendientes_mem", {})

    total_pend = len(df_pend)
    with st.expander(
        f"📌 Actividades Pendientes de Completar ({total_pend}) — Clic para desplegar",
        expanded=False,
    ):
        if df_pend.empty:
            st.success("No hay actividades pendientes por completar.")
        else:
            c_lim, c_act = st.columns([1, 1])
            with c_lim:
                limite_ver = st.selectbox(
                    "Mostrar cantidad",
                    [5, 10, 20, total_pend] if total_pend > 20 else [5, 10, total_pend],
                    index=0,
                    key="limite_pendientes_ver",
                )
            with c_act:
                filtro_pend_act = st.selectbox(
                    "Filtrar acción pendiente",
                    ["Todas", "Trasilado", "Envasado"],
                    key="filtro_pend_act",
                )

            df_pend_vista = df_pend.copy()
            if filtro_pend_act != "Todas":
                df_pend_vista = df_pend_vista[df_pend_vista["actividad"] == filtro_pend_act].copy()

            df_pend_vista = df_pend_vista.head(int(limite_ver))
            st.caption(
                f"Mostrando **{len(df_pend_vista)}** de **{total_pend}** pendiente(s). Completá Producto, Origen y Destino para cerrarlas."
            )

            for idx, fila in df_pend_vista.iterrows():
                ev_id = fila.get("id")
                etiqueta_id = ev_id if ev_id is not None else idx
                act_actual = fila.get("actividad") if fila.get("actividad") in ("Trasilado", "Envasado") else "Trasilado"
                titulo_exp = f"⏳ {act_actual} · {fila['fecha_hora_fmt']} hs (ID: {etiqueta_id})"

                with st.expander(titulo_exp, expanded=False):
                    col_img, col_form = st.columns([1, 1.8])
                    img_fuente = _obtener_imagen_evento(supabase_client, fila)
                    img_bytes_ia = img_fuente if isinstance(img_fuente, (bytes, bytearray)) else None

                    with col_img:
                        if img_fuente:
                            st.image(img_fuente, caption="Foto del evento", width="stretch")
                        else:
                            foto_revisar = st.file_uploader(
                                "Adjuntar / ver foto para extraer datos",
                                type=["jpg", "jpeg", "png"],
                                key=f"foto_pend_{etiqueta_id}",
                            )
                            if foto_revisar is not None:
                                img_bytes_ia = foto_revisar.getvalue()
                                if ev_id is not None:
                                    fotos_mem[str(ev_id)] = img_bytes_ia
                                st.image(img_bytes_ia, caption="Foto cargada", width="stretch")

                        if img_bytes_ia and st.button("✨ Extraer con foto (IA)", key=f"btn_ia_{etiqueta_id}"):
                            with st.spinner("Leyendo captura..."):
                                try:
                                    leido = analizar_foto_scada_actividad(img_bytes_ia, "image/jpeg")
                                    st.session_state[f"sug_pend_{etiqueta_id}"] = leido
                                    st.rerun()
                                except Exception as e:
                                    st.warning(f"No se pudo leer automáticamente: {e}")

                    sug = st.session_state.get(f"sug_pend_{etiqueta_id}") or {}
                    prod_ini = _normalizar_opcion(
                        str(sug.get("producto_destino") or fila.get("producto_destino") or ""),
                        PRODUCTOS_OPCIONES,
                    )
                    orig_ini = _normalizar_opcion(
                        str(sug.get("origen_detectado") or fila.get("origen_detectado") or ""),
                        ORIGENES_OPCIONES,
                    )
                    dest_ini = _normalizar_opcion(
                        str(sug.get("destino_detectado") or fila.get("destino_detectado") or ""),
                        DESTINOS_OPCIONES,
                    )
                    act_ini = sug.get("actividad") if sug.get("actividad") in ("Trasilado", "Envasado") else act_actual

                    with col_form:
                        with st.form(f"form_resolver_pend_{etiqueta_id}"):
                            actividad_sel = st.selectbox(
                                "Acción",
                                ["Trasilado", "Envasado"],
                                index=0 if act_ini == "Trasilado" else 1,
                                key=f"act_pend_{etiqueta_id}",
                            )
                            producto_sel = st.selectbox(
                                "Producto",
                                PRODUCTOS_OPCIONES,
                                index=PRODUCTOS_OPCIONES.index(prod_ini) if prod_ini in PRODUCTOS_OPCIONES else 0,
                                key=f"prod_pend_{etiqueta_id}",
                            )
                            origen_sel = st.selectbox(
                                "Origen",
                                ORIGENES_OPCIONES,
                                index=ORIGENES_OPCIONES.index(orig_ini) if orig_ini in ORIGENES_OPCIONES else 0,
                                key=f"orig_pend_{etiqueta_id}",
                            )
                            destino_sel = st.selectbox(
                                "Destino",
                                DESTINOS_OPCIONES,
                                index=DESTINOS_OPCIONES.index(dest_ini) if dest_ini in DESTINOS_OPCIONES else 0,
                                key=f"dest_pend_{etiqueta_id}",
                            )

                            if st.form_submit_button("💾 Guardar Detalle y Marcar Resuelto", type="primary"):
                                cadena_resumen = (
                                    f"{actividad_sel}: {origen_sel or '?'} → {destino_sel or '?'} ({producto_sel or '?'})"
                                )
                                update_payload = {
                                    "actividad": actividad_sel,
                                    "cadena": cadena_resumen,
                                    "origen_detectado": origen_sel or None,
                                    "destino_detectado": destino_sel or None,
                                    "producto_origen": producto_sel or None,
                                    "producto_destino": producto_sel or None,
                                    "origen_registro": "dashboard_resuelto",
                                }
                                try:
                                    query = supabase_client.table("eventos_transilado_envasado").update(update_payload)
                                    if ev_id is not None:
                                        query = query.eq("id", ev_id).execute()
                                    else:
                                        query = query.eq("fecha_hora_evento", fila["fecha_hora_evento"]).execute()
                                    st.session_state.pop(f"sug_pend_{etiqueta_id}", None)
                                    st.success("✅ Actividad actualizada.")
                                    st.rerun()
                                except Exception as e:
                                    st.error(f"❌ Error al actualizar actividad: {e}")

    st.divider()
    st.markdown("#### 📋 Historial Diario Registrado")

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
            "Consultar fecha (Historial Trasilados y Envasados)",
            value=fecha_ini_date,
            key="calendario_trasilados_envasados",
        )
    with col_f2:
        filtro_act = st.selectbox(
            "Filtrar actividad",
            ["Todas", "Trasilado", "Envasado"],
            key="filtro_act_te",
        )

    df_filtrado = df_ev[df_ev["fecha_dia"] == fecha_sel_ev.isoformat()].copy()
    if filtro_act != "Todas":
        df_filtrado = df_filtrado[df_filtrado["actividad"] == filtro_act].copy()

    if df_filtrado.empty:
        st.info(f"No hay registros de trasilado o envasado para el {fecha_sel_ev.strftime('%d/%m/%Y')}.")
        return

    df_mostrar = df_filtrado.assign(fecha_hora_evento=df_filtrado["fecha_hora_fmt"])
    cols_mostrar = [
        c
        for c in [
            "fecha_hora_evento",
            "actividad",
            "producto_destino",
            "origen_detectado",
            "destino_detectado",
            "origen_registro",
        ]
        if c in df_mostrar.columns
    ]
    st.dataframe(
        df_mostrar[cols_mostrar],
        width="stretch",
        hide_index=True,
        column_config={
            "fecha_hora_evento": "Fecha / Hora",
            "actividad": "Acción",
            "producto_destino": "Producto",
            "origen_detectado": "Origen",
            "destino_detectado": "Destino",
            "origen_registro": "Estado / Vía",
        },
    )

    st.markdown("##### ✏️ Corregir Registro / Ver Fotos del Día")
    st.caption(f"Las fotos se conservan por **{DIAS_RETENCION_FOTOS} días** para auditoría y corrección; luego se limpian automáticamente.")

    for idx_f, r in df_filtrado.iterrows():
        ev_id = r.get("id")
        etiqueta_id = ev_id if ev_id is not None else idx_f
        act_actual = r.get("actividad") if r.get("actividad") in ("Trasilado", "Envasado") else "Trasilado"
        prod_actual = _normalizar_opcion(str(r.get("producto_destino") or ""), PRODUCTOS_OPCIONES)
        orig_actual = _normalizar_opcion(str(r.get("origen_detectado") or ""), ORIGENES_OPCIONES)
        dest_actual = _normalizar_opcion(str(r.get("destino_detectado") or ""), DESTINOS_OPCIONES)
        tiene_foto = bool(str(r.get("foto_path") or "").strip())

        resumen_titulo = (
            f"{r['fecha_hora_fmt']} — {act_actual} | "
            f"{prod_actual or 'sin prod.'} ({orig_actual or '?'} → {dest_actual or '?'})"
            f"{' · 🖼️' if tiene_foto else ''}"
        )

        with st.expander(resumen_titulo, expanded=False):
            col_f_img, col_f_ed = st.columns([1, 1.8])

            with col_f_img:
                img_hist = _obtener_imagen_evento(supabase_client, r)
                if img_hist:
                    st.image(img_hist, caption="Foto del evento", width="stretch")
                else:
                    st.caption("Sin foto disponible (o ya limpiada tras 15 días).")

            with col_f_ed:
                with st.form(f"form_corregir_hist_{etiqueta_id}"):
                    act_corr = st.selectbox(
                        "Acción",
                        ["Trasilado", "Envasado"],
                        index=0 if act_actual == "Trasilado" else 1,
                        key=f"corr_act_{etiqueta_id}",
                    )
                    prod_corr = st.selectbox(
                        "Producto",
                        PRODUCTOS_OPCIONES,
                        index=PRODUCTOS_OPCIONES.index(prod_actual) if prod_actual in PRODUCTOS_OPCIONES else 0,
                        key=f"corr_prod_{etiqueta_id}",
                    )
                    orig_corr = st.selectbox(
                        "Origen",
                        ORIGENES_OPCIONES,
                        index=ORIGENES_OPCIONES.index(orig_actual) if orig_actual in ORIGENES_OPCIONES else 0,
                        key=f"corr_orig_{etiqueta_id}",
                    )
                    dest_corr = st.selectbox(
                        "Destino",
                        DESTINOS_OPCIONES,
                        index=DESTINOS_OPCIONES.index(dest_actual) if dest_actual in DESTINOS_OPCIONES else 0,
                        key=f"corr_dest_{etiqueta_id}",
                    )

                    if st.form_submit_button("✏️ Guardar Corrección", type="primary"):
                        cadena_corr = (
                            f"{act_corr}: {orig_corr or '?'} → {dest_corr or '?'} ({prod_corr or '?'})"
                        )
                        corr_payload = {
                            "actividad": act_corr,
                            "cadena": cadena_corr,
                            "origen_detectado": orig_corr or None,
                            "destino_detectado": dest_corr or None,
                            "producto_origen": prod_corr or None,
                            "producto_destino": prod_corr or None,
                            "origen_registro": "dashboard_corregido",
                        }
                        try:
                            q_corr = supabase_client.table("eventos_transilado_envasado").update(corr_payload)
                            if ev_id is not None:
                                q_corr = q_corr.eq("id", ev_id).execute()
                            else:
                                q_corr = q_corr.eq("fecha_hora_evento", r["fecha_hora_evento"]).execute()
                            st.success("✅ Registro corregido.")
                            st.rerun()
                        except Exception as e:
                            st.error(f"❌ Error al guardar corrección: {e}")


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

limpiar_fotos_antiguas(supabase)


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

        resumen_3x0_map, df_tramos_rango = calcular_desglose_3x0_por_fecha(
            supabase_client,
            [fecha_sel_corte],
        )
        resumen_dia = resumen_3x0_map.get(
            fecha_sel_corte,
            {"pan_3x0": 0.0, "pasta_3x0": 0.0, "otro_3x0": 0.0, "tramos_total": 0, "tramos_sin_receta": 0},
        )

        df_corte_filtrado = df_corte_disp[df_corte_disp["fecha_corte"] == fecha_sel_corte].copy()

        # Se elimina "receta_hab" ("Receta Habilitada") y se incorporan "kg_3x0_pan" y "kg_3x0_pasta" desde Aumax
        cols_c = [
            "fecha_corte",
            "kg_dia_trigo",
            "kg_dia_3x0",
            "kg_3x0_pan",
            "kg_3x0_pasta",
            "kg_dia_4x0",
            "kg_dia_semolin",
            "kg_dia_afrechillo",
        ]

        if not df_corte_filtrado.empty:
            df_corte_filtrado["kg_3x0_pan"] = resumen_dia["pan_3x0"]
            df_corte_filtrado["kg_3x0_pasta"] = resumen_dia["pasta_3x0"]

            cols_ok = [c for c in cols_c if c in df_corte_filtrado.columns]
            for col_kg in [
                "kg_dia_trigo",
                "kg_dia_3x0",
                "kg_3x0_pan",
                "kg_3x0_pasta",
                "kg_dia_4x0",
                "kg_dia_semolin",
                "kg_dia_afrechillo",
            ]:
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
                    "kg_dia_trigo": st.column_config.NumberColumn("Trigo (kg)", format="%d"),
                    "kg_dia_3x0": st.column_config.NumberColumn("3x0 (kg)", format="%d"),
                    "kg_3x0_pan": st.column_config.NumberColumn("3/0 Pan (kg)", format="%d"),
                    "kg_3x0_pasta": st.column_config.NumberColumn("3/0 Pasta (kg)", format="%d"),
                    "kg_dia_4x0": st.column_config.NumberColumn("4x0 (kg)", format="%d"),
                    "kg_dia_semolin": st.column_config.NumberColumn("Semolín B5 (kg)", format="%d"),
                    "kg_dia_afrechillo": st.column_config.NumberColumn("Afrechillo (kg)", format="%d"),
                },
            )
            render_control_cruce_operarios(supabase_client, fecha_sel_corte, df_tramos_rango, resumen_dia)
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
        COLORES_PRODUCTOS = {
            "H000": "#636EFA",
            "H0000": "#00CC96",
            "SEMOLIN": "#AB63FA",
            "SUBPRODUCTO": "#FFA15A",
            "HARINA TAPERA": "#19D3F3",
            "SEM/FINO/GRUESO": "#FF6692",
        }
        ORDEN_PRODUCTOS = [
            "H000",
            "H0000",
            "SEMOLIN",
            "SUBPRODUCTO",
            "HARINA TAPERA",
            "SEM/FINO/GRUESO",
        ]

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

                st.subheader("🛑 Paradas por Turno (Horas)")
                if not df_paradas.empty and "registro_id" in df_paradas.columns:
                    df_par_dia = df_paradas[df_paradas["registro_id"].isin(ids_dia)].copy()
                    if not df_par_dia.empty:
                        df_par_dia = df_par_dia.merge(
                            df_fecha[["id", "turno", "orden"]],
                            left_on="registro_id",
                            right_on="id",
                            how="inner",
                        )
                        df_par_dia = df_par_dia.sort_values(by=["orden", "registro_id"])
                        df_par_resumen = df_par_dia[["turno", "motivo", "horas_parada"]].copy()
                        df_par_resumen.columns = ["Turno", "Motivo", "Horas de Parada"]
                        st.dataframe(df_par_resumen, hide_index=True, width="stretch")
                    else:
                        st.info("No se registraron paradas de planta en este día.")
                else:
                    st.info("No se registraron paradas de planta en este día.")

            with col_res_der:
                st.subheader("📦 Acumulado por Producto en el Día (Kg)")
                if not df_prod_dia.empty:
                    df_acum = df_prod_dia.groupby("producto", as_index=False)["cantidad_kg"].sum()
                    fig_d = px.bar(
                        df_acum,
                        x="producto",
                        y="cantidad_kg",
                        text="cantidad_kg",
                        color="producto",
                        color_discrete_map=COLORES_PRODUCTOS,
                        category_orders={"producto": ORDEN_PRODUCTOS},
                    )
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
                    fig_b = px.bar(
                        df_p_act,
                        x="producto",
                        y="cantidad_kg",
                        text="cantidad_kg",
                        color="producto",
                        color_discrete_map=COLORES_PRODUCTOS,
                        category_orders={"producto": ORDEN_PRODUCTOS},
                    )
                    fig_b.update_traces(texttemplate="%{text:,.0f} kg", textposition="outside")
                    st.plotly_chart(fig_b, width="stretch")
                else:
                    st.info("No hay desglose de productos para este turno.")
            with col_r:
                st.subheader("📊 Distribución Porcentual (%)")
                if not df_p_act.empty:
                    fig_t = px.pie(
                        df_p_act,
                        names="producto",
                        values="porcentaje",
                        color="producto",
                        color_discrete_map=COLORES_PRODUCTOS,
                        hole=0.4,
                    )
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
