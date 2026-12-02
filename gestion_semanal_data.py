from datetime import date, datetime, timedelta
import numpy as np
import pandas as pd
from supabase import Client, create_client

SUPABASE_URL = "https://wyvnwrvumqpztsjyhcgx.supabase.co"
SUPABASE_KEY = "sb_publishable_sXggrAG_UTWzoN_XPWL_fg_AW80e0Tc"


def _get_supabase_client(url: str | None = None, key: str | None = None) -> Client:
    return create_client(url or SUPABASE_URL, key or SUPABASE_KEY)


def obtener_inicio_sabado(val) -> str | None:
    """Devuelve el sábado de inicio de la semana operativa (Sáb-Vie) en formato YYYY-MM-DD."""
    if val is None or pd.isna(val):
        return None

    dt = None
    if isinstance(val, datetime):
        dt = val.date()
    elif isinstance(val, date):
        dt = val
    elif isinstance(val, str):
        s = val.strip()
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
            try:
                dt = datetime.strptime(s[:10], fmt).date()
                break
            except ValueError:
                continue
    if dt is None:
        return None

    dias_desde_sabado = (dt.weekday() - 5) % 7
    return (dt - timedelta(days=dias_desde_sabado)).strftime("%Y-%m-%d")


def fmt_val(val, fmt="{:,.1f}", sufijo="", default="—") -> str:
    """Formatea valores numéricos de forma segura, devolviendo '—' ante NaN o None."""
    if val is None or pd.isna(val):
        return default
    try:
        num = float(val)
        if np.isnan(num) or np.isinf(num):
            return default
        return f"{fmt.format(num)}{sufijo}"
    except (ValueError, TypeError):
        s = str(val).strip()
        return s if s else default


def fmt_pct(ratio, decimales=1, con_signo=False, default="—") -> str:
    """Convierte porcentaje o proporción (0..1 o 0..100) en texto legible sin nan%."""
    if ratio is None or pd.isna(ratio):
        return default
    try:
        val = float(ratio)
        if np.isnan(val) or np.isinf(val):
            return default
        pct = val * 100.0 if -1.5 <= val <= 1.5 and val != 0 else val
        if con_signo:
            return f"{pct:+.{decimales}f}%"
        return f"{pct:.{decimales}f}%"
    except (ValueError, TypeError):
        return default


def _seguro_div(num, den) -> float:
    if num is None or den is None or pd.isna(num) or pd.isna(den):
        return np.nan
    num_f, den_f = float(num), float(den)
    if np.isnan(num_f) or np.isnan(den_f) or den_f <= 0:
        return np.nan
    return num_f / den_f


def _to_float(val) -> float:
    if val is None or pd.isna(val):
        return np.nan
    try:
        v = float(val)
        return np.nan if (np.isnan(v) or np.isinf(v)) else v
    except (ValueError, TypeError):
        return np.nan


def _leer_tabla_supabase(client: Client, tabla: str, fecha_desde: str | None = None) -> pd.DataFrame:
    query = client.table(tabla).select("*")
    if fecha_desde and tabla in ("poc_gestion_semanal", "poc_eventos_semanales", "poc_laboratorio_semanal"):
        query = query.gte("inicio_sab", fecha_desde)
    resp = query.execute()
    filas = resp.data or []
    return pd.DataFrame(filas)


def _calcular_harina_corte_00_por_semana(df_aumax: pd.DataFrame) -> dict[str, dict[str, float]]:
    """
    Calcula diferencias diarias en cortes de 00:00 (en kg -> convertidas a toneladas)
    para 3x0, 4x0, balanza 5 (semolín) y afrechillo, agrupadas por inicio_sab (Sáb-Vie).
    """
    vacio = {}
    if df_aumax is None or df_aumax.empty or "fecha_registro" not in df_aumax.columns:
        return vacio

    df = df_aumax.copy()
    dt_series = pd.to_datetime(df["fecha_registro"], errors="coerce", utc=True)
    df = df[dt_series.notna()].copy()
    if df.empty:
        return vacio

    dt_local = dt_series.loc[df.index].dt.tz_convert("America/Argentina/Buenos_Aires").dt.tz_localize(None)
    df["dt_local"] = dt_local
    df["fecha_dia"] = df["dt_local"].dt.date
    df["segundos_dia"] = (
        df["dt_local"].dt.hour * 3600 + df["dt_local"].dt.minute * 60 + df["dt_local"].dt.second
    )
    df = df.sort_values("dt_local")

    df["dist_00"] = (df["segundos_dia"] - 86400).abs().clip(upper=df["segundos_dia"])
    cortes_00 = (
        df.sort_values(["fecha_dia", "dist_00", "dt_local"])
        .groupby("fecha_dia", as_index=False)
        .first()
        .sort_values("fecha_dia")
        .reset_index(drop=True)
    )

    if cortes_00.empty:
        return vacio

    cols_balanzas = {
        "3x0": "total_blz_3x0",
        "4x0": "total_blz_4x0",
        "semolin": "total_balanza_5",
        "afrechillo": "total_blz_afrch",
    }

    for clave, col in cols_balanzas.items():
        if col in cortes_00.columns:
            serie_num = pd.to_numeric(cortes_00[col], errors="coerce")
            diff_kg = serie_num.diff()
            diff_kg = diff_kg.where(diff_kg >= 0, np.nan)
            cortes_00[f"t_{clave}"] = diff_kg / 1000.0
        else:
            cortes_00[f"t_{clave}"] = np.nan

    cortes_00["inicio_sab"] = cortes_00["fecha_dia"].apply(obtener_inicio_sabado)
    cortes_00 = cortes_00[cortes_00["inicio_sab"].notna()]

    resultado: dict[str, dict[str, float]] = {}
    for sab, grp in cortes_00.groupby("inicio_sab"):
        t_3x0 = grp["t_3x0"].sum(min_count=1)
        t_4x0 = grp["t_4x0"].sum(min_count=1)
        t_sem = grp["t_semolin"].sum(min_count=1)
        t_afr = grp["t_afrechillo"].sum(min_count=1)

        componentes = [v for v in (t_3x0, t_4x0, t_sem) if pd.notna(v)]
        t_harina_total = float(sum(componentes)) if componentes else np.nan

        resultado[str(sab)] = {
            "harina_total_00_t": t_harina_total,
            "t_3x0_00_t": float(t_3x0) if pd.notna(t_3x0) else np.nan,
            "t_4x0_00_t": float(t_4x0) if pd.notna(t_4x0) else np.nan,
            "semolin_00_t": float(t_sem) if pd.notna(t_sem) else np.nan,
            "afrechillo_00_t": float(t_afr) if pd.notna(t_afr) else np.nan,
        }

    return resultado


def _acumular_paradas_semana_h(
    client: Client,
    sab: str,
    vie: str,
    fallback_h: float,
) -> float:
    """
    Acumula minutos de parada de producción diaria en [sab, vie] y devuelve horas (min / 60).
    Si no hay tabla/columna diaria configurada o no hay filas, usa fallback_h.
    """
    posibles_tablas = [
        ("produccion_diaria", "fecha", "minutos_parada"),
        ("registro_produccion_diaria", "fecha", "minutos_parada"),
        ("produccion_horaria", "fecha", "minutos"),
    ]
    for tabla, col_fecha, col_min in posibles_tablas:
        try:
            resp = client.table(tabla).select(f"{col_fecha},{col_min}").gte(col_fecha, sab).lte(col_fecha, vie).execute()
            filas = resp.data or []
            if filas:
                df_p = pd.DataFrame(filas)
                mins = pd.to_numeric(df_p.get(col_min), errors="coerce").dropna()
                if not mins.empty:
                    return float(mins.sum()) / 60.0
        except Exception:
            continue
    return fallback_h


def consolidar_gestion_semanal(
    supabase_url: str | None = None,
    supabase_key: str | None = None,
    fecha_desde_plan: str = "2026-10-31",
    incluir_aumax_totales: bool = True,
) -> dict:
    """
    Consolida la vista Gestión Semanal (Sáb-Vie, sin envasado) desde Supabase:
      - poc_gestion_semanal
      - poc_eventos_semanales
      - poc_laboratorio_semanal
      - aumax_registros_totales (cortes 00:00 en kg -> t)
    """
    client = _get_supabase_client(supabase_url, supabase_key)

    df_gest = _leer_tabla_supabase(client, "poc_gestion_semanal", fecha_desde=fecha_desde_plan)
    if df_gest.empty:
        return {
            "resumen_semanal": pd.DataFrame(),
            "laboratorio_semanal": pd.DataFrame(),
            "aumax_totales": pd.DataFrame(),
        }

    df_gest["inicio_sab"] = df_gest["inicio_sab"].apply(obtener_inicio_sabado)
    df_gest = df_gest[df_gest["inicio_sab"].notna()].copy()
    df_gest = df_gest.sort_values("inicio_sab").reset_index(drop=True)

    df_ev = _leer_tabla_supabase(client, "poc_eventos_semanales", fecha_desde=fecha_desde_plan)
    if not df_ev.empty and "inicio_sab" in df_ev.columns:
        df_ev["inicio_sab"] = df_ev["inicio_sab"].apply(obtener_inicio_sabado)

    df_lab = _leer_tabla_supabase(client, "poc_laboratorio_semanal", fecha_desde=fecha_desde_plan)
    if not df_lab.empty and "inicio_sab" in df_lab.columns:
        df_lab["inicio_sab"] = df_lab["inicio_sab"].apply(obtener_inicio_sabado)

    df_aumax = pd.DataFrame()
    corte_00_por_sem: dict[str, dict[str, float]] = {}
    if incluir_aumax_totales:
        df_aumax = _leer_tabla_supabase(client, "aumax_registros_totales", fecha_desde=fecha_desde_plan)
        if not df_aumax.empty:
            if "inicio_sab" in df_aumax.columns:
                df_aumax["inicio_sab"] = df_aumax["inicio_sab"].apply(obtener_inicio_sabado)
            corte_00_por_sem = _calcular_harina_corte_00_por_semana(df_aumax)

    filas = []
    for _, row in df_gest.iterrows():
        sab = row["inicio_sab"]
        vie = (
            str(row["fin_vie"])[:10]
            if "fin_vie" in row and pd.notna(row["fin_vie"])
            else (datetime.strptime(sab, "%Y-%m-%d").date() + timedelta(days=6)).strftime("%Y-%m-%d")
        )

        # --- BLOQUE 1: TRIGO ---
        trigo_plan = _to_float(row.get("trigo_plan_t"))
        if np.isnan(trigo_plan):
            trigo_plan = _to_float(row.get("objetivo_trigo_t"))

        trigo_real_cargado = _to_float(row.get("trigo_real_cargado_t"))
        trigo_molido = _to_float(row.get("trigo_molido_t"))

        if not np.isnan(trigo_real_cargado) and trigo_real_cargado > 0:
            trigo_real_acum = trigo_real_cargado
            fuente_trigo = "poc_gestion_semanal (trigo_real_cargado_t)"
        elif not np.isnan(trigo_molido) and trigo_molido > 0:
            trigo_real_acum = trigo_molido
            fuente_trigo = "poc_gestion_semanal (trigo_molido_t)"
        else:
            trigo_real_acum = np.nan
            fuente_trigo = "Sin dato real"

        dias_real_raw = _to_float(row.get("dias_dato_real"))
        if not np.isnan(dias_real_raw) and dias_real_raw > 0:
            dias_con_real = min(float(dias_real_raw), 7.0)
        elif not np.isnan(trigo_real_acum):
            dias_con_real = 7.0
        else:
            dias_con_real = 0.0

        if dias_con_real > 0 and not np.isnan(trigo_plan) and trigo_plan > 0:
            plan_acum_dias_real = trigo_plan * (dias_con_real / 7.0)
        else:
            plan_acum_dias_real = np.nan

        avance_vs_dias_real = _seguro_div(trigo_real_acum, plan_acum_dias_real)
        desvio_vs_dias_real_t = (
            trigo_real_acum - plan_acum_dias_real
            if (not np.isnan(trigo_real_acum) and not np.isnan(plan_acum_dias_real))
            else np.nan
        )

        avance_vs_plan_sem = _seguro_div(trigo_real_acum, trigo_plan)
        desvio_vs_plan_sem_t = (
            trigo_real_acum - trigo_plan
            if (not np.isnan(trigo_real_acum) and not np.isnan(trigo_plan))
            else np.nan
        )

        proyeccion_cierre_t = (
            trigo_real_acum / (dias_con_real / 7.0)
            if (not np.isnan(trigo_real_acum) and dias_con_real > 0)
            else np.nan
        )
        cumpl_proy_pct = _seguro_div(proyeccion_cierre_t, trigo_plan)

        # --- BLOQUE 2: HORAS / PARADAS ---
        horas_plan = _to_float(row.get("horas_plan_h"))
        horas_reales = _to_float(row.get("horas_reales_h"))
        if np.isnan(horas_reales):
            horas_reales = _to_float(row.get("horas_trabajadas"))

        dif_horas = _to_float(row.get("dif_real_plan_h"))
        if np.isnan(dif_horas) and not np.isnan(horas_reales) and not np.isnan(horas_plan):
            dif_horas = horas_reales - horas_plan

        eventos_min = _to_float(row.get("eventos_total_min"))
        eventos_h = _to_float(row.get("eventos_h"))
        if np.isnan(eventos_h) and not np.isnan(eventos_min):
            eventos_h = eventos_min / 60.0

        tiempo_paradas_h = _acumular_paradas_semana_h(client, sab, vie, fallback_h=eventos_h)

        # --- BLOQUE 3: HARINAS / EXTRACCIÓN (sin envasado) ---
        datos_00 = corte_00_por_sem.get(sab, {})
        harina_00_t = datos_00.get("harina_total_00_t", np.nan)
        t_3x0_00_t = datos_00.get("t_3x0_00_t", np.nan)
        t_4x0_00_t = datos_00.get("t_4x0_00_t", np.nan)
        semolin_00_t = datos_00.get("semolin_00_t", np.nan)
        afrechillo_00_t = datos_00.get("afrechillo_00_t", np.nan)

        plan_harina_total = _to_float(row.get("plan_harina_total_t"))
        real_harina_total = _to_float(row.get("real_harina_total_t"))
        if np.isnan(real_harina_total):
            real_harina_total = harina_00_t

        meta_extraccion = _to_float(row.get("meta_extraccion_pct"))
        extraccion_real = _to_float(row.get("extraccion_real_pct"))
        if np.isnan(extraccion_real):
            extraccion_real = _seguro_div(real_harina_total, trigo_real_acum)

        desvio_extraccion = (
            extraccion_real - meta_extraccion
            if (not np.isnan(extraccion_real) and not np.isnan(meta_extraccion))
            else np.nan
        )

        productos_semana = []
        for etiqueta, col_plan, col_real, fallback_real in [
            ("3/0 total", "plan_30_total_t", "real_30_total_t", t_3x0_00_t),
            ("3/0 pasta", "plan_30_pasta_t", "real_30_pasta_t", np.nan),
            ("3/0 pan", "plan_30_pan_t", "real_30_pan_t", np.nan),
            ("4/0", "plan_40_t", "real_40_t", t_4x0_00_t),
            ("TP", "plan_tp_t", "real_tp_t", np.nan),
            ("Semolín", "plan_semolin_t", "real_semolin_t", semolin_00_t),
            ("Afrechillo", "plan_afrechillo_t", "real_afrechillo_t", afrechillo_00_t),
            ("Salvado grueso", "plan_salvado_grueso_t", None, np.nan),
            ("Salvado fino", "plan_salvado_fino_t", None, np.nan),
            ("Semita", "plan_semita_t", None, np.nan),
        ]:
            p_val = _to_float(row.get(col_plan)) if col_plan else np.nan
            r_val = _to_float(row.get(col_real)) if col_real else np.nan
            if np.isnan(r_val):
                r_val = fallback_real
            desv_p = (r_val - p_val) if (not np.isnan(r_val) and not np.isnan(p_val)) else np.nan
            cumpl_p = _seguro_div(r_val, p_val)
            productos_semana.append({
                "producto": etiqueta,
                "plan_t": p_val,
                "real_t": r_val,
                "desvio_t": desv_p,
                "cumpl": cumpl_p,
            })

        filas.append({
            "inicio_sab": sab,
            "fin_vie": vie,
            "dias_con_real": dias_con_real,
            "fuente_trigo": fuente_trigo,
            # Trigo
            "trigo_plan_sem_t": trigo_plan,
            "trigo_real_acum_t": trigo_real_acum,
            "plan_acum_dias_real_t": plan_acum_dias_real,
            "avance_vs_dias_real": avance_vs_dias_real,
            "desvio_vs_dias_real_t": desvio_vs_dias_real_t,
            "avance_vs_plan_sem": avance_vs_plan_sem,
            "desvio_vs_plan_sem_t": desvio_vs_plan_sem_t,
            "proyeccion_cierre_t": proyeccion_cierre_t,
            "cumpl_proy_pct": cumpl_proy_pct,
            # Horas / Paradas
            "horas_plan_h": horas_plan,
            "horas_reales_h": horas_reales,
            "dif_horas_h": dif_horas,
            "tiempo_paradas_h": tiempo_paradas_h,
            # Harinas / Extracción
            "plan_harina_total_t": plan_harina_total,
            "real_harina_total_t": real_harina_total,
            "meta_extraccion": meta_extraccion,
            "extraccion_real": extraccion_real,
            "desvio_extraccion": desvio_extraccion,
            "productos_semana": productos_semana,
        })

    df_resumen = pd.DataFrame(filas)
    df_lab_out = pd.DataFrame()
    if not df_lab.empty:
        df_lab_out = df_lab.merge(
            df_resumen[["inicio_sab", "fin_vie"]], on="inicio_sab", how="inner"
        )

    return {
        "resumen_semanal": df_resumen,
        "laboratorio_semanal": df_lab_out,
        "aumax_totales": df_aumax,
    }
