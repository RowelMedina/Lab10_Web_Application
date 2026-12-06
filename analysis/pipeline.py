# analysis/pipeline.py
import json
import math
import os
import zipfile
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.animation as animation
import numpy as np
import pandas as pd
import plotly.graph_objects as go


TOPIC_ID = "IND-03"
PROJECT_TITLE = "Effluent Cooling Rates Across Process Streams (IND-03)"
DATASET_ARCHIVE = "2026-12-05T04-41-00.547Z-download.zip"
DATASET_SUBDIR = "2026-12-05T04-41-00.547Z-download"


class PipelineError(Exception):
    """Raised when a deterministic validation or processing error occurs."""


def resolve_data_sources(data_dir: str) -> Dict[str, Optional[str]]:
    """Locate CSV files either directly in data_dir, inside extracted folder, or inside the ZIP."""
    os.makedirs(data_dir, exist_ok=True)
    archive_path = os.path.join(data_dir, DATASET_ARCHIVE)
    extracted_dir = os.path.join(data_dir, DATASET_SUBDIR)

    if os.path.isfile(archive_path) and not os.path.isdir(extracted_dir):
        with zipfile.ZipFile(archive_path, "r") as zf:
            zf.extractall(data_dir)

    search_roots = [extracted_dir, data_dir]
    suffixes = {
        "channel_measurements": "channel-measurements.csv",
        "combined_metadata": "combined-metadata.csv",
        "daily": "daily.csv",
        "monitoring_locations": "monitoring-locations.csv",
        "time_series_metadata": "time-series-metadata.csv",
    }
    found: Dict[str, Optional[str]] = {k: None for k in suffixes}
    for key, suffix in suffixes.items():
        for root in search_roots:
            if not os.path.isdir(root):
                continue
            for fname in os.listdir(root):
                if fname.endswith(suffix):
                    found[key] = os.path.join(root, fname)
                    break
            if found[key]:
                break
    return found


def _find_col(columns: List[str], candidates: List[str]) -> Optional[str]:
    lower_map = {c.strip().lower(): c for c in columns}
    for cand in candidates:
        if cand.lower() in lower_map:
            return lower_map[cand.lower()]
    for col in columns:
        lc = col.strip().lower()
        for cand in candidates:
            if cand.lower() in lc:
                return col
    return None


def load_dataset(data_dir: str) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Stage 1: Load approved dataset files and verify required columns exist."""
    sources = resolve_data_sources(data_dir)
    primary_path = sources.get("channel_measurements") or sources.get("daily")
    if not primary_path or not os.path.isfile(primary_path):
        raise PipelineError(
            "Approved dataset CSV not found in data/ (expected channel-measurements.csv or daily.csv)."
        )

    try:
        df = pd.read_csv(primary_path, low_memory=False)
    except Exception as exc:
        raise PipelineError(f"Failed to read CSV file '{os.path.basename(primary_path)}': {exc}") from exc

    if df.empty:
        raise PipelineError("Loaded dataset contains zero rows.")

    cols = list(df.columns)
    temp_col = _find_col(cols, ["temperature", "temp", "water_temperature", "effluent_temp", "value", "mean", "avg"])
    time_col = _find_col(cols, ["timestamp", "time", "datetime", "date", "recorded_at", "measured_at"])
    system_col = _find_col(cols, ["system_id", "system", "location_id", "station_id", "site_id", "channel_id", "monitoring_location_id"])
    stream_col = _find_col(cols, ["stream", "process_stream", "parameter", "variable", "metric", "name", "channel_name"])

    if temp_col is None or time_col is None:
        raise PipelineError(
            f"Missing required temperature or timestamp/date columns. Available columns: {cols[:15]}"
        )

    # Optionally merge metadata if available
    meta_info: Dict[str, Any] = {"primary_file": os.path.basename(primary_path), "raw_rows": int(len(df))}
    for m_key in ("time_series_metadata", "combined_metadata", "monitoring_locations"):
        m_path = sources.get(m_key)
        if m_path and os.path.isfile(m_path):
            try:
                mdf = pd.read_csv(m_path, low_memory=False)
                meta_info[m_key] = {"file": os.path.basename(m_path), "rows": int(len(mdf)), "columns": list(mdf.columns)}
                join_keys = [c for c in set(df.columns).intersection(set(mdf.columns)) if "id" in c.lower() or "location" in c.lower() or "channel" in c.lower()]
                if join_keys and len(mdf) > 0:
                    jk = join_keys[0]
                    non_dup = [c for c in mdf.columns if c == jk or c not in df.columns]
                    df = df.merge(mdf[non_dup].drop_duplicates(subset=[jk]), on=jk, how="left")
            except Exception:
                pass

    mapped = {
        "temp_col": temp_col,
        "time_col": time_col,
        "system_col": system_col or time_col,
        "stream_col": stream_col,
        "meta_info": meta_info,
    }
    return df, mapped


def standardize_data(df: pd.DataFrame, mapped: Dict[str, Any]) -> Tuple[pd.DataFrame, Dict[str, int]]:
    """Stage 2: Convert numeric & datetime fields, normalize units (deg C), record conversion failures."""
    out = df.copy()
    temp_col = mapped["temp_col"]
    time_col = mapped["time_col"]
    system_col = mapped["system_col"]
    stream_col = mapped["stream_col"]

    raw_temp = out[temp_col]
    out["temp_c"] = pd.to_numeric(raw_temp, errors="coerce")
    temp_fail = int(out["temp_c"].isna().sum() - raw_temp.isna().sum())

    # If Fahrenheit indicator exists in column name or stream name, convert to Celsius
    if "f" in temp_col.lower() and "c" not in temp_col.lower() and "eff" not in temp_col.lower():
        out["temp_c"] = (out["temp_c"] - 32.0) * (5.0 / 9.0)

    raw_ts = out[time_col]
    out["event_time"] = pd.to_datetime(raw_ts, errors="coerce", utc=False)
    time_fail = int(out["event_time"].isna().sum() - raw_ts.isna().sum())

    if mapped["system_col"] != time_col:
        out["system_id"] = out[system_col].fillna("SYS-UNKNOWN").astype(str).str.strip()
    else:
        out["system_id"] = "STREAM-MAIN"

    if stream_col and stream_col in out.columns:
        out["process_stream"] = out[stream_col].fillna("Effluent Stream").astype(str).str.strip()
    else:
        out["process_stream"] = "Effluent Process Stream"

    out = out.dropna(subset=["event_time"]).sort_values(["system_id", "event_time"]).reset_index(drop=True)

    # Elapsed hours per system_id
    out["elapsed_hours"] = (
        out.groupby("system_id")["event_time"]
        .transform(lambda s: (s - s.iloc[0]).dt.total_seconds() / 3600.0)
    )
    out["delta_temp_c"] = out.groupby("system_id")["temp_c"].diff()
    out["delta_hours"] = out.groupby("system_id")["elapsed_hours"].diff()
    out["cooling_rate_c_per_hr"] = np.where(
        out["delta_hours"] > 0,
        out["delta_temp_c"] / out["delta_hours"],
        np.nan,
    )

    conv_summary = {
        "temperature_conversion_failures": max(0, temp_fail),
        "timestamp_conversion_failures": max(0, time_fail),
    }
    return out, conv_summary


def filter_subset(df: pd.DataFrame, max_systems: int = 2) -> Tuple[pd.DataFrame, str, Dict[str, Any]]:
    """Stage 3: Apply unique filter selecting primary matched systems/process streams with sufficient observations."""
    if df.empty:
        raise PipelineError("Cannot filter an empty dataset.")

    counts = df["system_id"].value_counts()
    valid_systems = [sys_id for sys_id, cnt in counts.items() if cnt >= 5 and str(sys_id).strip() != ""]
    if len(valid_systems) >= 2:
        selected_systems = valid_systems[:max_systems]
    elif len(valid_systems) == 1:
        selected_systems = valid_systems
    else:
        selected_systems = list(counts.index[:max_systems])

    if not selected_systems:
        raise PipelineError("Filter produced an empty subset; no valid system IDs available.")

    filtered = df[df["system_id"].isin(selected_systems)].copy().reset_index(drop=True)
    if filtered.empty:
        raise PipelineError("Filtered subset contains zero rows.")

    filter_desc = f"system_id IN {selected_systems} (same process stream, >=5 observations per stream)"
    filter_meta = {
        "filter_expression": filter_desc,
        "selected_systems": selected_systems,
        "rows_after_filter": int(len(filtered)),
    }
    return filtered, filter_desc, filter_meta


def clean_data(df: pd.DataFrame, conv_summary: Dict[str, int]) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Stage 4: Handle missing values, remove duplicate records, flag invalid & outlier values."""
    if df.empty:
        raise PipelineError("Cannot clean an empty dataset.")

    initial_rows = int(len(df))
    dup_mask = df.duplicated(subset=["system_id", "event_time", "temp_c"], keep="first")
    duplicates_removed = int(dup_mask.sum())
    work = df[~dup_mask].copy()

    missing_temp_before = int(work["temp_c"].isna().sum())
    # Physical validity check for effluent water temperature (0 to 100 deg C)
    invalid_phys_mask = work["temp_c"].notna() & ((work["temp_c"] < 0.0) | (work["temp_c"] > 100.0))
    invalid_flagged = int(invalid_phys_mask.sum())
    work["invalid_flag"] = invalid_phys_mask

    # Linear interpolation per system_id for missing interior temperatures, then drop remaining NaNs
    work["temp_c_clean"] = (
        work.groupby("system_id")["temp_c"]
        .transform(lambda s: s.interpolate(method="linear", limit_direction="both"))
    )
    unrecoverable_missing = int(work["temp_c_clean"].isna().sum())
    work = work.dropna(subset=["temp_c_clean"]).copy()
    work["temp_c"] = work["temp_c_clean"]

    # Recompute cooling rate after cleaning temperature
    work = work.sort_values(["system_id", "event_time"]).reset_index(drop=True)
    work["elapsed_hours"] = (
        work.groupby("system_id")["event_time"]
        .transform(lambda s: (s - s.iloc[0]).dt.total_seconds() / 3600.0)
    )
    work["delta_temp_c"] = work.groupby("system_id")["temp_c"].diff()
    work["delta_hours"] = work.groupby("system_id")["elapsed_hours"].diff()
    work["cooling_rate_c_per_hr"] = np.where(
        work["delta_hours"] > 0,
        work["delta_temp_c"] / work["delta_hours"],
        np.nan,
    )

    # IQR outlier flagging on cooling_rate_c_per_hr (preserved in dataset, flagged for review)
    valid_rates = work["cooling_rate_c_per_hr"].dropna().to_numpy(dtype=float)
    if len(valid_rates) >= 4:
        q1, q3 = np.percentile(valid_rates, [25, 75])
        iqr = q3 - q1
        lower_fence = q1 - 1.5 * iqr
        upper_fence = q3 + 1.5 * iqr
        work["rate_outlier_flag"] = (
            work["cooling_rate_c_per_hr"].notna()
            & ((work["cooling_rate_c_per_hr"] < lower_fence) | (work["cooling_rate_c_per_hr"] > upper_fence))
        )
    else:
        work["rate_outlier_flag"] = False

    outliers_flagged = int(work["rate_outlier_flag"].sum())
    exclusions = int(initial_rows - len(work))

    cleaning_summary = {
        "rows_before_cleaning": initial_rows,
        "duplicates_removed": duplicates_removed,
        "missing_temperature_values": missing_temp_before,
        "unrecoverable_missing_excluded": unrecoverable_missing,
        "conversions_recorded": conv_summary,
        "invalid_values_flagged": invalid_flagged,
        "outliers_flagged_iqr": outliers_flagged,
        "rows_excluded": exclusions,
        "final_row_count": int(len(work)),
    }
    return work, cleaning_summary


def _compute_var_stats(arr: np.ndarray, ddof: int = 1) -> Dict[str, Any]:
    clean = arr[~np.isnan(arr)].astype(float)
    n = int(clean.size)
    if n == 0:
        return {"count": 0, "mean": None, "median": None, "std": None, "var": None, "iqr": None, "range": None, "skewness": None}
    mean_val = float(np.mean(clean))
    median_val = float(np.median(clean))
    var_val = float(np.var(clean, ddof=ddof)) if n > ddof else None
    std_val = float(np.sqrt(var_val)) if var_val is not None else None
    q25, q75 = np.percentile(clean, [25, 75])
    iqr_val = float(q75 - q25)
    range_val = float(np.max(clean) - np.min(clean))
    if n >= 3 and std_val is not None and std_val > 0:
        m3 = float(np.mean((clean - mean_val) ** 3))
        skew_val = float(m3 / (std_val ** 3))
    else:
        skew_val = None
    return {
        "count": n,
        "mean": round(mean_val, 4),
        "median": round(median_val, 4),
        "std": round(std_val, 4) if std_val is not None else None,
        "var": round(var_val, 4) if var_val is not None else None,
        "iqr": round(iqr_val, 4),
        "range": round(range_val, 4),
        "skewness": round(skew_val, 4) if skew_val is not None else None,
    }


def analyze_data(df: pd.DataFrame, ddof: int = 1) -> Dict[str, Any]:
    """Stage 5: Compute descriptive stats, distribution, IQR outliers, correlation, and group comparisons."""
    if len(df) < 2:
        raise PipelineError("Insufficient observations for statistical analysis (need at least 2 cleaned rows).")

    temps = df["temp_c"].to_numpy(dtype=float)
    rates_series = df["cooling_rate_c_per_hr"].dropna()
    rates = rates_series.to_numpy(dtype=float)

    temp_stats = _compute_var_stats(temps, ddof=ddof)
    rate_stats = _compute_var_stats(rates, ddof=ddof)

    # Pearson correlation between elapsed_hours and temp_c
    paired = df[["elapsed_hours", "temp_c"]].dropna()
    x_arr = paired["elapsed_hours"].to_numpy(dtype=float)
    y_arr = paired["temp_c"].to_numpy(dtype=float)
    if len(x_arr) >= 2 and np.std(x_arr, ddof=ddof) > 0 and np.std(y_arr, ddof=ddof) > 0:
        corr_matrix = np.corrcoef(x_arr, y_arr)
        pearson_r = float(corr_matrix[0, 1])
    else:
        pearson_r = None

    # Group comparison across system_id
    groups: List[Dict[str, Any]] = []
    for sys_id, gdf in df.groupby("system_id"):
        g_temp = gdf["temp_c"].to_numpy(dtype=float)
        g_rate = gdf["cooling_rate_c_per_hr"].dropna().to_numpy(dtype=float)
        groups.append({
            "system_id": str(sys_id),
            "n": int(len(gdf)),
            "temp_mean_c": round(float(np.mean(g_temp)), 4),
            "temp_median_c": round(float(np.median(g_temp)), 4),
            "temp_std_c": round(float(np.std(g_temp, ddof=ddof)), 4) if len(g_temp) > ddof else None,
            "rate_mean_c_per_hr": round(float(np.mean(g_rate)), 4) if len(g_rate) > 0 else None,
            "rate_median_c_per_hr": round(float(np.median(g_rate)), 4) if len(g_rate) > 0 else None,
            "time_start": str(gdf["event_time"].min()),
            "time_end": str(gdf["event_time"].max()),
        })

    return {
        "ddof_convention": f"Sample statistics (ddof={ddof})",
        "units": {
            "temperature": "deg C",
            "elapsed_time": "hours (hr)",
            "cooling_rate": "deg C / hr",
            "variance_temperature": "(deg C)^2",
            "variance_cooling_rate": "(deg C / hr)^2",
        },
        "temperature_stats": temp_stats,
        "cooling_rate_stats": rate_stats,
        "correlation_elapsed_vs_temp": {
            "method": "Pearson product-moment correlation coefficient (r)",
            "r": round(pearson_r, 4) if pearson_r is not None else None,
            "n_pairs": int(len(x_arr)),
        },
        "group_comparisons": groups,
        "time_range": {
            "start": str(df["event_time"].min()),
            "end": str(df["event_time"].max()),
        },
        "interpretations": {
            "descriptive": (
                f"Effluent temperature across {temp_stats['count']} cleaned records has mean {temp_stats['mean']} deg C "
                f"and median {temp_stats['median']} deg C (SD {temp_stats['std']} deg C, variance {temp_stats['var']} (deg C)^2). "
                f"Cooling rate averages {rate_stats['mean']} deg C/hr (median {rate_stats['median']} deg C/hr); negative values "
                f"indicate cooling over consecutive intervals while positive values indicate reheating or thermal influx."
            ),
            "distribution": (
                f"Temperature IQR is {temp_stats['iqr']} deg C with skewness {temp_stats['skewness']}; "
                f"cooling rate IQR is {rate_stats['iqr']} deg C/hr with skewness {rate_stats['skewness']}."
            ),
            "outliers": (
                f"{int(df['rate_outlier_flag'].sum())} interval cooling-rate observation(s) exceeded 1.5*IQR fences and were flagged "
                f"rather than automatically dropped, as rapid shifts can reflect batch discharge changes or sensor transients."
            ),
            "correlation": (
                f"Pearson r between elapsed time (hr) and effluent temperature (deg C) is {pearson_r if pearson_r is not None else 'N/A'} "
                f"(linear association only; does not establish causation without flow and ambient thermal controls)."
            ),
            "groups": (
                f"Compared {len(groups)} process system group(s) on the same effluent stream; differences in mean temperature "
                f"and cooling rate reflect system-specific residence/sampling behavior within the observed window."
            ),
        },
    }


def generate_visualizations(
    df: pd.DataFrame,
    static_dir: str,
    anim_dir: str,
) -> Dict[str, Any]:
    """Stage 6: Generate 3 static graphs (PNG) and 2 playable animations (HTML + MP4/HTML)."""
    os.makedirs(static_dir, exist_ok=True)
    os.makedirs(anim_dir, exist_ok=True)

    spider_red = "#D90429"
    spider_dark = "#8D0A1F"
    spider_navy = "#1D3A8A"

    # 1. Static Graph 1: Cooling Curve (Temperature vs Elapsed Time by System ID)
    g1_path = os.path.join(static_dir, "cooling_curve.png")
    fig, ax = plt.subplots(figsize=(8.2, 4.4), dpi=130)
    palette = [spider_red, spider_navy, "#157347", "#B45309"]
    for idx, (sys_id, gdf) in enumerate(df.groupby("system_id")):
        ax.plot(
            gdf["elapsed_hours"],
            gdf["temp_c"],
            marker="o",
            markersize=3.5,
            linewidth=1.8,
            color=palette[idx % len(palette)],
            label=f"System: {sys_id}",
        )
    ax.set_title("IND-03 Effluent Cooling Curve Across Process Systems")
    ax.set_xlabel("Elapsed Time (hours)")
    ax.set_ylabel("Effluent Temperature (deg C)")
    ax.grid(True, linestyle="--", alpha=0.4)
    ax.legend()
    fig.tight_layout()
    fig.savefig(g1_path)
    plt.close(fig)

    # 2. Static Graph 2: Cooling Rate Distribution (Histogram + IQR Fences)
    g2_path = os.path.join(static_dir, "cooling_rate_distribution.png")
    rates = df["cooling_rate_c_per_hr"].dropna().to_numpy(dtype=float)
    fig, ax = plt.subplots(figsize=(8.2, 4.4), dpi=130)
    if len(rates) > 0:
        ax.hist(rates, bins=min(20, max(5, int(math.sqrt(len(rates))) * 2)), color=spider_red, alpha=0.82, edgecolor="#4A0410")
        ax.axvline(float(np.median(rates)), color=spider_dark, linestyle="--", linewidth=1.8, label=f"Median ({np.median(rates):.2f} deg C/hr)")
        ax.axvline(0.0, color="#111827", linestyle=":", linewidth=1.4, label="Zero Change (0.0 deg C/hr)")
        ax.legend()
    ax.set_title("Distribution of Effluent Cooling Rates")
    ax.set_xlabel("Cooling Rate (deg C / hr)")
    ax.set_ylabel("Observation Count")
    ax.grid(True, linestyle="--", alpha=0.4)
    fig.tight_layout()
    fig.savefig(g2_path)
    plt.close(fig)

    # 3. Static Graph 3: System Temperature Comparison Boxplot
    g3_path = os.path.join(static_dir, "system_temperature_boxplot.png")
    fig, ax = plt.subplots(figsize=(8.2, 4.4), dpi=130)
    grouped_temps = [gdf["temp_c"].to_numpy(dtype=float) for _, gdf in df.groupby("system_id")]
    group_labels = [str(sid) for sid, _ in df.groupby("system_id")]
    if grouped_temps:
        bp = ax.boxplot(grouped_temps, tick_labels=group_labels, patch_artist=True)
        for patch in bp["boxes"]:
            patch.set_facecolor("#FDECEE")
            patch.set_edgecolor(spider_red)
    ax.set_title("Effluent Temperature Spread by System ID")
    ax.set_xlabel("System ID")
    ax.set_ylabel("Effluent Temperature (deg C)")
    ax.grid(True, axis="y", linestyle="--", alpha=0.4)
    fig.tight_layout()
    fig.savefig(g3_path)
    plt.close(fig)

    # 4. Playable Animation 1 (Plotly HTML): Animated Temperature Progression Over Elapsed Time
    anim1_html = os.path.join(anim_dir, "animated_temperature_progression.html")
    sample_df = df.head(min(len(df), 120)).copy()
    systems_unique = list(sample_df["system_id"].unique())
    x_min, x_max = float(sample_df["elapsed_hours"].min()), float(sample_df["elapsed_hours"].max())
    y_min, y_max = float(sample_df["temp_c"].min()), float(sample_df["temp_c"].max())
    pad_y = max(0.5, 0.1 * (y_max - y_min))

    frames = []
    step_count = min(25, len(sample_df))
    indices = np.linspace(1, len(sample_df), num=max(2, step_count), dtype=int)
    for idx_val in indices:
        sub = sample_df.iloc[: int(idx_val)]
        f_traces = []
        for s_idx, sid in enumerate(systems_unique):
            s_sub = sub[sub["system_id"] == sid]
            f_traces.append(go.Scatter(
                x=s_sub["elapsed_hours"],
                y=s_sub["temp_c"],
                mode="lines+markers",
                name=f"{sid}",
                line=dict(color=spider_red if s_idx == 0 else spider_navy, width=2.5),
            ))
        frames.append(go.Frame(data=f_traces, name=f"frame_{int(idx_val)}"))

    init_traces = []
    first_sub = sample_df.iloc[: int(indices[0])]
    for s_idx, sid in enumerate(systems_unique):
        s_sub = first_sub[first_sub["system_id"] == sid]
        init_traces.append(go.Scatter(
            x=s_sub["elapsed_hours"],
            y=s_sub["temp_c"],
            mode="lines+markers",
            name=f"{sid}",
            line=dict(color=spider_red if s_idx == 0 else spider_navy, width=2.5),
        ))

    fig_anim1 = go.Figure(
        data=init_traces,
        frames=frames,
        layout=go.Layout(
            title="Animated Effluent Temperature Progression (Frame = Cumulative Elapsed Steps)",
            xaxis=dict(title="Elapsed Time (hours)", range=[x_min, max(x_min + 0.1, x_max)]),
            yaxis=dict(title="Effluent Temperature (deg C)", range=[y_min - pad_y, y_max + pad_y]),
            updatemenus=[dict(
                type="buttons",
                showactive=False,
                buttons=[
                    dict(label="Play", method="animate", args=[None, {"frame": {"duration": 220, "redraw": True}, "fromcurrent": True}]),
                    dict(label="Pause", method="animate", args=[[None], {"frame": {"duration": 0, "redraw": False}, "mode": "immediate"}]),
                ],
            )],
        ),
    )
    fig_anim1.write_html(anim1_html, full_html=True, include_plotlyjs="cdn")

    # 5. Playable Animation 2 (Matplotlib JS/HTML + MP4 attempt): Animated Cooling Rate Reveal
    anim2_html = os.path.join(anim_dir, "animated_cooling_rate_progression.html")
    anim2_mp4 = os.path.join(anim_dir, "animated_cooling_rate_progression.mp4")
    rate_df = df.dropna(subset=["cooling_rate_c_per_hr"]).head(min(80, len(df))).copy()
    fig_m, ax_m = plt.subplots(figsize=(8.0, 4.2), dpi=120)
    line_m, = ax_m.plot([], [], marker="o", color=spider_red, linewidth=2)
    ax_m.set_title("Animated Cooling Rate Progression Over Elapsed Time")
    ax_m.set_xlabel("Elapsed Time (hours)")
    ax_m.set_ylabel("Cooling Rate (deg C / hr)")
    ax_m.grid(True, linestyle="--", alpha=0.4)

    if len(rate_df) >= 2:
        rx = rate_df["elapsed_hours"].to_numpy(dtype=float)
        ry = rate_df["cooling_rate_c_per_hr"].to_numpy(dtype=float)
        ax_m.set_xlim(float(rx.min()), max(float(rx.min()) + 0.1, float(rx.max())))
        ry_pad = max(0.5, 0.15 * float(ry.max() - ry.min()))
        ax_m.set_ylim(float(ry.min()) - ry_pad, float(ry.max()) + ry_pad)
        n_frames = min(20, len(rx))
        f_idx = np.linspace(1, len(rx), num=max(2, n_frames), dtype=int)

        def _update(i: int):
            end_i = int(f_idx[i])
            line_m.set_data(rx[:end_i], ry[:end_i])
            return (line_m,)

        ani = animation.FuncAnimation(fig_m, _update, frames=len(f_idx), interval=250, blit=True)
        with open(anim2_html, "w", encoding="utf-8") as f_out:
            f_out.write(ani.to_jshtml())
        try:
            writer = animation.FFMpegWriter(fps=5)
            ani.save(anim2_mp4, writer=writer)
        except Exception:
            anim2_mp4 = None
    else:
        with open(anim2_html, "w", encoding="utf-8") as f_out:
            f_out.write("<p>Insufficient cooling rate intervals for animation.</p>")
        anim2_mp4 = None
    plt.close(fig_m)

    return {
        "static_graphs": [
            {"filename": "cooling_curve.png", "title": "Effluent Cooling Curve", "meaning": "Temperature (deg C) over elapsed time (hr) per process system."},
            {"filename": "cooling_rate_distribution.png", "title": "Cooling Rate Distribution", "meaning": "Histogram of dT/dt (deg C/hr) showing cooling vs. reheating intervals."},
            {"filename": "system_temperature_boxplot.png", "title": "System Temperature Boxplot", "meaning": "Median, IQR, and spread of effluent temperatures across compared system IDs."},
        ],
        "animations": [
            {
                "id": "temp_progression",
                "title": "Animated Temperature Progression",
                "html_filename": "animated_temperature_progression.html",
                "frame_meaning": "Each frame advances cumulative elapsed observations (hours) along the effluent stream.",
                "has_mp4": False,
            },
            {
                "id": "rate_progression",
                "title": "Animated Cooling Rate Progression",
                "html_filename": "animated_cooling_rate_progression.html",
                "mp4_filename": "animated_cooling_rate_progression.mp4" if anim2_mp4 else None,
                "frame_meaning": "Each frame reveals sequential interval cooling rates (deg C/hr) over elapsed time.",
                "has_mp4": bool(anim2_mp4),
            },
        ],
    }


def export_outputs(
    cleaned_df: pd.DataFrame,
    stats_result: Dict[str, Any],
    cleaning_summary: Dict[str, Any],
    filter_meta: Dict[str, Any],
    tables_dir: str,
) -> Dict[str, str]:
    """Stage 8: Save cleaned CSV, numerical results JSON, and cleaning summary JSON."""
    os.makedirs(tables_dir, exist_ok=True)
    cleaned_csv_path = os.path.join(tables_dir, "cleaned_effluent_ind03.csv")
    stats_json_path = os.path.join(tables_dir, "statistical_results_ind03.json")
    summary_json_path = os.path.join(tables_dir, "cleaning_summary_ind03.json")

    cleaned_df.to_csv(cleaned_csv_path, index=False)
    with open(stats_json_path, "w", encoding="utf-8") as f:
        json.dump(stats_result, f, indent=2)
    with open(summary_json_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "topic_id": TOPIC_ID,
                "project_title": PROJECT_TITLE,
                "filter": filter_meta,
                "cleaning": cleaning_summary,
                "generated_at_utc": datetime.utcnow().isoformat() + "Z",
            },
            f,
            indent=2,
        )

    return {
        "cleaned_csv": os.path.basename(cleaned_csv_path),
        "stats_json": os.path.basename(stats_json_path),
        "summary_json": os.path.basename(summary_json_path),
    }


def run_full_pipeline(
    data_dir: str,
    static_dir: str,
    anim_dir: str,
    tables_dir: str,
    ddof: int = 1,
) -> Dict[str, Any]:
    """Execute Stages 1 through 8 and return structured results for protected Flask views."""
    raw_df, mapped = load_dataset(data_dir)
    std_df, conv_summary = standardize_data(raw_df, mapped)
    filtered_df, filter_desc, filter_meta = filter_subset(std_df)
    cleaned_df, cleaning_summary = clean_data(filtered_df, conv_summary)
    stats_result = analyze_data(cleaned_df, ddof=ddof)
    viz_result = generate_visualizations(cleaned_df, static_dir=static_dir, anim_dir=anim_dir)
    exports = export_outputs(
        cleaned_df=cleaned_df,
        stats_result=stats_result,
        cleaning_summary=cleaning_summary,
        filter_meta=filter_meta,
        tables_dir=tables_dir,
    )

    preview_cols = [
        c for c in ["system_id", "process_stream", "event_time", "elapsed_hours", "temp_c", "cooling_rate_c_per_hr", "rate_outlier_flag"]
        if c in cleaned_df.columns
    ]
    preview_rows = cleaned_df[preview_cols].head(15).copy()
    preview_rows["event_time"] = preview_rows["event_time"].astype(str)
    for col in ["elapsed_hours", "temp_c", "cooling_rate_c_per_hr"]:
        if col in preview_rows.columns:
            preview_rows[col] = preview_rows[col].round(4)

    return {
        "topic_id": TOPIC_ID,
        "project_title": PROJECT_TITLE,
        "dataset_source": mapped["meta_info"],
        "filter_expression": filter_desc,
        "filter_meta": filter_meta,
        "cleaning_summary": cleaning_summary,
        "stats": stats_result,
        "visualizations": viz_result,
        "exports": exports,
        "preview_columns": preview_cols,
        "preview_records": preview_rows.to_dict(orient="records"),
        "generated_at_utc": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"),
    }