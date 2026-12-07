import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from io import BytesIO
from datetime import date

st.set_page_config(
    page_title="Coating Manufacturing Quality Dashboard",
    page_icon="📊",
    layout="wide"
)

PROCESS_SHEETS = [
    "Cathode Coating", "Anode Coating",
    "Cathode Pressing", "Anode Pressing",
    "Cathode Slitting", "Anode Slitting"
]
META_COLS = {
    "TestDate", "Week", "Production Date", "ProductCName", "MasterLotNo",
    "LotNo", "BatchNo", "ProcessName", "MachineName", "INQty", "OutQty",
    "ScrapQty", "FPY", "Process", "Row_Index"
}
CHART_TEMPLATE = "plotly_white"

st.markdown("""
<style>
.block-container {padding-top: 1.2rem; padding-bottom: 2rem;}
[data-testid="stMetric"] {background:#f7f9fc;border:1px solid #e4e9f0;
 padding:12px;border-radius:10px;}
h1,h2,h3 {letter-spacing:-0.3px;}
</style>
""", unsafe_allow_html=True)

st.title("Coating Manufacturing Quality Dashboard")
st.caption("Production Performance • FPY • Defect Analysis • SPC • CPK / PPK")
st.info("Upload production data and measurement data separately. The dashboard uses the selected source and filters for each analysis.")

# ---------------- COMMON HELPERS ----------------
@st.cache_data(show_spinner=False)
def load_production_workbook(file_bytes):
    xls = pd.ExcelFile(BytesIO(file_bytes))
    frames = []
    for sheet in PROCESS_SHEETS:
        if sheet not in xls.sheet_names:
            continue
        df = pd.read_excel(xls, sheet_name=sheet)
        if not {"Production Date", "INQty", "OutQty"}.issubset(df.columns):
            continue
        df["Production Date"] = pd.to_datetime(
            df["Production Date"], errors="coerce"
        ).dt.normalize()
        for col in ["INQty", "OutQty", "ScrapQty"]:
            if col not in df.columns:
                df[col] = 0
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)
        df = df.dropna(subset=["Production Date"]).copy()
        if "ProductCName" in df.columns:
            df = df[df["ProductCName"].astype(str).str.contains(
                "DQ", case=False, na=False
            )].copy()
        df["Process"] = sheet
        frames.append(df)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)

@st.cache_data(show_spinner=False)
def load_measurement_file(file_bytes, file_name):
    bio = BytesIO(file_bytes)
    ext = file_name.lower().rsplit(".", 1)[-1]
    if ext == "csv":
        return {"Sheet1": pd.read_csv(bio)}
    xls = pd.ExcelFile(bio)
    return {s: pd.read_excel(xls, sheet_name=s) for s in xls.sheet_names}

def get_defect_columns(df):
    cols = []
    for c in df.columns:
        if c in META_COLS:
            continue
        numeric = pd.to_numeric(df[c], errors="coerce")
        if numeric.notna().any():
            cols.append(c)
    return cols

def add_period_column(df, interval, week_start):
    out = df.copy()
    dt = out["Production Date"]
    if interval == "Daily":
        out["Period"] = dt.dt.floor("D")
        out["Period Label"] = out["Period"].dt.strftime("%d-%b-%Y")
    elif interval == "Monthly":
        out["Period"] = dt.dt.to_period("M").dt.start_time
        out["Period Label"] = out["Period"].dt.strftime("%b-%Y")
    else:
        # Convert selected week-start day into pandas weekday number.
        weekday_map = {"Monday": 0, "Tuesday": 1, "Wednesday": 2,
                       "Thursday": 3, "Friday": 4, "Saturday": 5, "Sunday": 6}
        offset = (dt.dt.weekday - weekday_map[week_start]) % 7
        out["Period"] = (dt - pd.to_timedelta(offset, unit="D")).dt.normalize()
        out["Period Label"] = (
            out["Period"].dt.strftime("%d-%b") + " week"
        )
    return out

def capability_metrics(values, lsl, target, usl):
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if len(values) < 2 or lsl >= usl:
        return None
    mean = float(np.mean(values))
    overall = float(np.std(values, ddof=1))
    mr = np.abs(np.diff(values))
    within = float(np.mean(mr) / 1.12838) if len(mr) else overall
    cp = (usl - lsl) / (6 * within) if within > 0 else np.nan
    cpl = (mean - lsl) / (3 * within) if within > 0 else np.nan
    cpu = (usl - mean) / (3 * within) if within > 0 else np.nan
    cpk = min(cpl, cpu) if np.isfinite(cpl) and np.isfinite(cpu) else np.nan
    pp = (usl - lsl) / (6 * overall) if overall > 0 else np.nan
    ppl = (mean - lsl) / (3 * overall) if overall > 0 else np.nan
    ppu = (usl - mean) / (3 * overall) if overall > 0 else np.nan
    ppk = min(ppl, ppu) if np.isfinite(ppl) and np.isfinite(ppu) else np.nan
    return {
        "N": len(values), "Mean": mean, "Overall StDev": overall,
        "Within StDev (MR)": within, "Cp": cp, "Cpk": cpk,
        "Pp": pp, "Ppk": ppk,
        "Below LSL": int(np.sum(values < lsl)),
        "Above USL": int(np.sum(values > usl)),
        "Out of Spec (%)": float(np.mean((values < lsl) | (values > usl)) * 100)
    }

# ---------------- SIDEBAR / DATA UPLOAD ----------------
with st.sidebar:
    st.header("1. Production Data")
    production_file = st.file_uploader(
        "Upload Electrode Defect List & Output Production.xlsx",
        type=["xlsx"], key="production_upload"
    )
    st.divider()
    st.header("2. Measurement / SPC Data")
    measurement_files = st.file_uploader(
        "Upload measurement Excel / CSV files",
        type=["xlsx", "xls", "csv"], accept_multiple_files=True,
        key="measurement_upload"
    )
    st.caption("For batch comparison, upload two or more measurement files.")
    st.divider()
    st.header("Dashboard information")
    st.caption("Developed for coating production and process quality analysis.")

production_data = pd.DataFrame()
if production_file is not None:
    try:
        production_data = load_production_workbook(production_file.getvalue())
    except Exception as exc:
        st.error(f"Production workbook could not be read: {exc}")

measurement_entries = []
for uploaded in measurement_files or []:
    try:
        sheets = load_measurement_file(uploaded.getvalue(), uploaded.name)
        # Use first sheet by default; user can select sheet per uploaded file below.
        measurement_entries.append((uploaded.name, sheets))
    except Exception as exc:
        st.error(f"Unable to read {uploaded.name}: {exc}")

# ---------------- TOP LEVEL FILTERS ----------------
if not production_data.empty:
    with st.sidebar:
        st.divider()
        st.header("Production filters")
        process_options = sorted(production_data["Process"].unique())
        selected_processes = st.multiselect(
            "Process", process_options, default=process_options
        )
        model_options = (
            sorted(production_data["ProductCName"].dropna().astype(str).unique())
            if "ProductCName" in production_data.columns else []
        )
        selected_models = st.multiselect(
            "Model", model_options, default=model_options
        )
        target_fpy = st.number_input(
            "FPY Target (%)", min_value=0.0, max_value=100.0,
            value=99.0, step=0.1
        )
        interval = st.selectbox(
            "Trend interval", ["Daily", "Weekly", "Monthly"], index=2
        )
        week_start = st.selectbox(
            "Weekly cut-off day",
            ["Monday", "Sunday", "Friday", "Saturday"],
            index=0
        )
        pmin = production_data["Production Date"].min().date()
        pmax = production_data["Production Date"].max().date()
        selected_dates = st.date_input(
            "Production date range", value=(pmin, pmax),
            min_value=pmin, max_value=pmax
        )

    if isinstance(selected_dates, (tuple, list)) and len(selected_dates) == 2:
        start_date, end_date = selected_dates
    else:
        start_date, end_date = pmin, pmax

    prod = production_data[
        production_data["Process"].isin(selected_processes)
        & production_data["Production Date"].between(
            pd.Timestamp(start_date), pd.Timestamp(end_date)
        )
    ].copy()
    if selected_models and "ProductCName" in prod.columns:
        prod = prod[prod["ProductCName"].astype(str).isin(selected_models)]
else:
    prod = pd.DataFrame()
    target_fpy = 99.0
    interval = "Monthly"
    week_start = "Monday"

# ---------------- NAVIGATION ----------------
pages = [
    "Overview", "FPY Analysis", "Defect Analysis",
    "SPC / CPK Analysis", "Batch Comparison", "Data & Export"
]
page = st.radio("Dashboard Module", pages, horizontal=True, label_visibility="collapsed")
st.divider()

# ---------------- PRODUCTION METRICS ----------------
def production_kpis(df):
    if df.empty:
        return 0, 0, 0, 0, 0
    inp = float(df["INQty"].sum())
    out = float(df["OutQty"].sum())
    scrap = float(df["ScrapQty"].sum())
    fpy = out / inp * 100 if inp else 0
    scrap_rate = scrap / inp * 100 if inp else 0
    defect_cols = get_defect_columns(df)
    defect_total = float(df[defect_cols].apply(
        pd.to_numeric, errors="coerce"
    ).fillna(0).sum().sum()) if defect_cols else 0
    defect_rate = defect_total / inp * 100 if inp else 0
    return inp, out, scrap, fpy, defect_rate

if page == "Overview":
    st.header("Production Overview")
    if prod.empty:
        st.warning("Upload the production Excel workbook to activate Production Overview, FPY and Defect Analysis.")
    else:
        inp, out, scrap, fpy, defect_rate = production_kpis(prod)
        c = st.columns(5)
        c[0].metric("Total Input", f"{inp:,.0f}")
        c[1].metric("Total Output", f"{out:,.0f}")
        c[2].metric("Total Scrap", f"{scrap:,.0f}")
        c[3].metric("Production FPY", f"{fpy:.2f}%")
        c[4].metric("Defect Rate", f"{defect_rate:.3f}%")
        st.caption("FPY follows the source workbook logic: total OutQty ÷ total INQty × 100. Confirm that OutQty represents first-pass accepted quantity before using it as official FPY.")
        st.subheader("FPY by Process")
        by_process = prod.groupby("Process", as_index=False).agg(
            Input=("INQty", "sum"), Output=("OutQty", "sum"),
            Scrap=("ScrapQty", "sum")
        )
        by_process["FPY (%)"] = np.where(
            by_process["Input"] > 0,
            by_process["Output"] / by_process["Input"] * 100, 0
        )
        fig = go.Figure(go.Bar(
            x=by_process["Process"], y=by_process["FPY (%)"],
            marker_color="#4472C4",
            text=by_process["FPY (%)"].map(lambda x: f"{x:.2f}%"),
            textposition="outside"
        ))
        fig.add_hline(y=target_fpy, line_color="#F28C00", line_width=3,
                      annotation_text=f"Target {target_fpy:.1f}%")
        fig.update_layout(template=CHART_TEMPLATE, height=430,
                          yaxis_title="FPY (%)", yaxis_ticksuffix="%",
                          margin=dict(t=55, b=90))
        st.plotly_chart(fig, use_container_width=True)
        st.subheader("Input / Output / Scrap by Process")
        fig2 = go.Figure()
        for col, color in [("Input", "#4472C4"), ("Output", "#2A8C6A"), ("Scrap", "#D96B27")]:
            fig2.add_trace(go.Bar(x=by_process["Process"], y=by_process[col], name=col, marker_color=color))
        fig2.update_layout(barmode="group", template=CHART_TEMPLATE, height=400,
                          yaxis_title="Quantity", margin=dict(t=30, b=90))
        st.plotly_chart(fig2, use_container_width=True)

elif page == "FPY Analysis":
    st.header("FPY Trend Analysis")
    if prod.empty:
        st.warning("Upload production data and select valid filters.")
    else:
        inp, out, scrap, fpy, defect_rate = production_kpis(prod)
        a, b, c, d = st.columns(4)
        a.metric("Process FPY", f"{fpy:.2f}%")
        b.metric("FPY Target", f"{target_fpy:.2f}%")
        c.metric("Total Input", f"{inp:,.0f}")
        d.metric("Total Output", f"{out:,.0f}")
        trend_raw = add_period_column(prod, interval, week_start)
        trend = trend_raw.groupby(["Period", "Period Label"], as_index=False).agg(
            Input=("INQty", "sum"), Output=("OutQty", "sum")
        )
        trend["FPY"] = np.where(trend["Input"] > 0, trend["Output"] / trend["Input"] * 100, 0)
        fig = go.Figure(go.Bar(
            x=trend["Period Label"], y=trend["FPY"], name="FPY",
            marker_color="#4472C4",
            text=trend["FPY"].map(lambda x: f"{x:.2f}%"),
            textposition="outside", cliponaxis=False
        ))
        fig.add_hline(y=target_fpy, line_color="#F28C00", line_width=3,
                      annotation_text=f"TARGET {target_fpy:.2f}%")
        fig.update_layout(template=CHART_TEMPLATE, height=480,
                          yaxis_title="FPY (%)", yaxis_ticksuffix="%",
                          margin=dict(t=60, b=100))
        st.plotly_chart(fig, use_container_width=True)
        st.dataframe(trend, use_container_width=True, hide_index=True)

elif page == "Defect Analysis":
    st.header("Defect Analysis")
    if prod.empty:
        st.warning("Upload production data and select valid filters.")
    else:
        defect_cols = get_defect_columns(prod)
        if not defect_cols:
            st.info("No numeric defect columns were detected in the selected process sheets.")
        else:
            total_input = float(prod["INQty"].sum())
            totals = prod[defect_cols].apply(
                pd.to_numeric, errors="coerce"
            ).fillna(0).sum().sort_values(ascending=False)
            totals = totals[totals > 0]
            if totals.empty:
                st.info("No defect quantity found for the selected filters.")
            else:
                pareto = totals.rename("Defect Qty").reset_index()
                pareto.columns = ["Defect Type", "Defect Qty"]
                total_defects = pareto["Defect Qty"].sum()
                pareto["Defect Rate (%)"] = (
                    pareto["Defect Qty"] / total_input * 100 if total_input else 0
                )
                pareto["Cumulative (%)"] = pareto["Defect Qty"].cumsum() / total_defects * 100
                st.subheader("Defect Pareto")
                fig = make_subplots(specs=[[{"secondary_y": True}]])
                fig.add_trace(go.Bar(
                    x=pareto["Defect Type"], y=pareto["Defect Rate (%)"],
                    name="Defect Rate", marker_color="#4472C4",
                    text=pareto["Defect Rate (%)"].map(lambda x: f"{x:.3f}%"),
                    textposition="outside", cliponaxis=False
                ), secondary_y=False)
                fig.add_trace(go.Scatter(
                    x=pareto["Defect Type"], y=pareto["Cumulative (%)"],
                    name="Cumulative Contribution", mode="lines+markers+text",
                    line=dict(color="#F28E00", width=3),
                    text=pareto["Cumulative (%)"].map(lambda x: f"{x:.1f}%"),
                    textposition="top center"
                ), secondary_y=True)
                fig.update_layout(template=CHART_TEMPLATE, height=480,
                                  hovermode="x unified", margin=dict(t=50, b=110))
                fig.update_yaxes(title_text="Defect Rate (%)", ticksuffix="%", secondary_y=False)
                fig.update_yaxes(title_text="Cumulative (%)", ticksuffix="%", range=[0, 110], secondary_y=True)
                fig.update_xaxes(tickangle=-35)
                st.plotly_chart(fig, use_container_width=True)
                st.subheader("Selected Defect Trend")
                selected_defect = st.selectbox("Choose defect type", pareto["Defect Type"].tolist())
                defect_interval = st.selectbox(
                    "Defect trend interval", ["Daily", "Weekly", "Monthly"],
                    index=["Daily", "Weekly", "Monthly"].index(interval)
                )
                defect_period = add_period_column(prod, defect_interval, week_start)
                dtrend = defect_period.groupby(["Period", "Period Label"], as_index=False).agg(
                    Defect_Qty=(selected_defect, "sum"), Input=("INQty", "sum")
                )
                dtrend["Defect Rate (%)"] = np.where(
                    dtrend["Input"] > 0, dtrend["Defect_Qty"] / dtrend["Input"] * 100, 0
                )
                figd = go.Figure(go.Bar(
                    x=dtrend["Period Label"], y=dtrend["Defect Rate (%)"],
                    marker_color="#D96B27",
                    text=dtrend["Defect Rate (%)"].map(lambda x: f"{x:.3f}%"),
                    textposition="outside"
                ))
                figd.update_layout(template=CHART_TEMPLATE, height=400,
                                   yaxis_title=f"{selected_defect} Rate (%)",
                                   yaxis_ticksuffix="%", margin=dict(t=35, b=90))
                st.plotly_chart(figd, use_container_width=True)
                st.dataframe(pareto, use_container_width=True, hide_index=True)

elif page == "SPC / CPK Analysis":
    st.header("SPC & Process Capability Analysis")
    if not measurement_entries:
        st.warning("Upload at least one measurement Excel or CSV file in the sidebar.")
    else:
        file_names = [x[0] for x in measurement_entries]
        chosen_file = st.selectbox("Measurement file", file_names)
        sheets = dict(measurement_entries)[chosen_file]
        chosen_sheet = st.selectbox("Worksheet", list(sheets.keys()), key="spc_sheet")
        raw_m = sheets[chosen_sheet].copy()
        numeric_cols = []
        for col in raw_m.columns:
            converted = pd.to_numeric(raw_m[col], errors="coerce")
            if converted.notna().sum() >= 2:
                raw_m[col] = converted
                numeric_cols.append(col)
        if not numeric_cols:
            st.error("No numeric measurement columns found in this worksheet.")
        else:
            chosen_cols = st.multiselect(
                "Measurement columns / subgroup channels",
                numeric_cols, default=[numeric_cols[0]]
            )
            if not chosen_cols:
                st.warning("Select at least one measurement column.")
            else:
                vals_matrix = raw_m[chosen_cols].apply(pd.to_numeric, errors="coerce")
                vals = vals_matrix.to_numpy(dtype=float).flatten()
                vals = vals[np.isfinite(vals)]
                if len(vals) < 2:
                    st.error("At least two valid measurement values are required.")
                else:
                    low = float(np.nanmin(vals))
                    high = float(np.nanmax(vals))
                    spread = max(high - low, abs(high) * 0.01, 1e-6)
                    c1, c2, c3 = st.columns(3)
                    lsl = c1.number_input("LSL", value=float(low - spread * 0.1), format="%.6f")
                    target = c2.number_input("Target", value=float(np.nanmean(vals)), format="%.6f")
                    usl = c3.number_input("USL", value=float(high + spread * 0.1), format="%.6f")
                    remove_outliers = st.checkbox("Mask extreme points using IQR rule", value=False)
                    analysis_vals = vals.copy()
                    removed = 0
                    if remove_outliers:
                        q1, q3 = np.percentile(analysis_vals, [25, 75])
                        iqr = q3 - q1
                        mask = (analysis_vals >= q1 - 1.5 * iqr) & (analysis_vals <= q3 + 1.5 * iqr)
                        removed = int((~mask).sum())
                        analysis_vals = analysis_vals[mask]
                    result = capability_metrics(analysis_vals, float(lsl), float(target), float(usl))
                    if result is None:
                        st.error("Invalid specification or insufficient measurement values.")
                    else:
                        st.caption(f"Values analysed: {result['N']:,} | Masked: {removed:,}. Within sigma is estimated using moving range (MR-bar / 1.12838) on the flattened sequence.")
                        m = st.columns(6)
                        m[0].metric("Mean", f"{result['Mean']:.4f}")
                        m[1].metric("Cp", f"{result['Cp']:.3f}")
                        m[2].metric("Cpk", f"{result['Cpk']:.3f}")
                        m[3].metric("Pp", f"{result['Pp']:.3f}")
                        m[4].metric("Ppk", f"{result['Ppk']:.3f}")
                        m[5].metric("Out of Spec", f"{result['Out of Spec (%)']:.2f}%")
                        st.subheader("Capability Histogram")
                        fig = go.Figure()
                        fig.add_trace(go.Histogram(x=analysis_vals, nbinsx=30, name="Measurement", marker_color="#78A2CC", opacity=0.8))
                        for x, label, color, dash in [
                            (lsl, "LSL", "#DC2626", "dash"),
                            (target, "Target", "#16A34A", "dot"),
                            (usl, "USL", "#DC2626", "dash")
                        ]:
                            fig.add_vline(x=x, line_color=color, line_dash=dash, line_width=2,
                                          annotation_text=f"{label}: {x:g}")
                        fig.update_layout(template=CHART_TEMPLATE, height=420,
                                          xaxis_title="Measurement", yaxis_title="Frequency")
                        st.plotly_chart(fig, use_container_width=True)
                        st.subheader("Measurement Trend")
                        trend_df = pd.DataFrame({"Sample": np.arange(1, len(analysis_vals)+1), "Value": analysis_vals})
                        figt = go.Figure(go.Scatter(x=trend_df["Sample"], y=trend_df["Value"], mode="lines+markers", name="Measurement"))
                        figt.add_hline(y=lsl, line_dash="dash", line_color="#DC2626", annotation_text="LSL")
                        figt.add_hline(y=target, line_dash="dot", line_color="#16A34A", annotation_text="Target")
                        figt.add_hline(y=usl, line_dash="dash", line_color="#DC2626", annotation_text="USL")
                        figt.update_layout(template=CHART_TEMPLATE, height=380, xaxis_title="Sample sequence", yaxis_title="Measurement")
                        st.plotly_chart(figt, use_container_width=True)
                        st.subheader("Box Plot")
                        figb = go.Figure(go.Box(y=analysis_vals, name="Measurement", boxpoints="outliers"))
                        figb.add_hline(y=lsl, line_dash="dash", line_color="#DC2626")
                        figb.add_hline(y=usl, line_dash="dash", line_color="#DC2626")
                        figb.update_layout(template=CHART_TEMPLATE, height=350)
                        st.plotly_chart(figb, use_container_width=True)
                        st.subheader("Capability Summary")
                        summary = pd.DataFrame([result])
                        summary.insert(0, "Parameter", ", ".join(map(str, chosen_cols)))
                        summary.insert(1, "LSL", lsl)
                        summary.insert(2, "Target", target)
                        summary.insert(3, "USL", usl)
                        st.dataframe(summary, use_container_width=True, hide_index=True)
                        spc_output = BytesIO()
                        with pd.ExcelWriter(spc_output, engine="openpyxl") as writer:
                            summary.to_excel(writer, sheet_name="SPC CPK Summary", index=False)
                        st.download_button(
                            "Download SPC / CPK Summary (Excel)",
                            data=spc_output.getvalue(),
                            file_name="SPC_CPK_Summary.xlsx",
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                        )

elif page == "Batch Comparison":
    st.header("Multi-Batch Measurement Comparison")
    if len(measurement_entries) < 2:
        st.info("Upload at least two measurement files to compare batches.")
    else:
        batch_results = []
        common_numeric = None
        batch_sheets = []
        for fname, shdict in measurement_entries:
            sheet = st.selectbox(f"Sheet – {fname}", list(shdict.keys()), key=f"batch_sheet_{fname}")
            dfb = shdict[sheet].copy()
            ncols = []
            for col in dfb.columns:
                conv = pd.to_numeric(dfb[col], errors="coerce")
                if conv.notna().sum() >= 2:
                    dfb[col] = conv
                    ncols.append(col)
            batch_sheets.append((fname, dfb, ncols))
            common_numeric = set(ncols) if common_numeric is None else common_numeric.intersection(ncols)
        if common_numeric:
            parameter = st.selectbox("Common measurement parameter", sorted(common_numeric))
            combined = []
            for fname, dfb, _ in batch_sheets:
                vals = pd.to_numeric(dfb[parameter], errors="coerce").dropna().to_numpy()
                combined.extend([{"Batch": fname, "Value": float(v)} for v in vals])
            comp = pd.DataFrame(combined)
            all_values = comp["Value"].to_numpy()
            lo, hi = float(np.min(all_values)), float(np.max(all_values))
            spread = max(hi-lo, abs(hi)*0.01, 1e-6)
            s1, s2, s3 = st.columns(3)
            lsl = s1.number_input("Comparison LSL", value=lo-spread*0.1, format="%.6f", key="cmp_lsl")
            target = s2.number_input("Comparison Target", value=float(np.mean(all_values)), format="%.6f", key="cmp_target")
            usl = s3.number_input("Comparison USL", value=hi+spread*0.1, format="%.6f", key="cmp_usl")
            for fname, group in comp.groupby("Batch"):
                met = capability_metrics(group["Value"], lsl, target, usl)
                if met:
                    batch_results.append({"Batch": fname, **met})
            if batch_results:
                result_df = pd.DataFrame(batch_results)
                st.subheader("Batch CPK / PPK Comparison")
                fig = go.Figure()
                fig.add_trace(go.Bar(x=result_df["Batch"], y=result_df["Cpk"], name="Cpk", marker_color="#4472C4"))
                fig.add_trace(go.Bar(x=result_df["Batch"], y=result_df["Ppk"], name="Ppk", marker_color="#D96B27"))
                fig.update_layout(barmode="group", template=CHART_TEMPLATE, height=430, yaxis_title="Capability Index")
                st.plotly_chart(fig, use_container_width=True)
                st.subheader("Overlaid Batch Distribution")
                figh = go.Figure()
                for fname, group in comp.groupby("Batch"):
                    figh.add_trace(go.Histogram(x=group["Value"], name=fname, opacity=0.45, nbinsx=30))
                figh.add_vline(x=lsl, line_dash="dash", line_color="#DC2626", annotation_text="LSL")
                figh.add_vline(x=usl, line_dash="dash", line_color="#DC2626", annotation_text="USL")
                figh.update_layout(barmode="overlay", template=CHART_TEMPLATE, height=430, xaxis_title=parameter, yaxis_title="Count")
                st.plotly_chart(figh, use_container_width=True)
                st.dataframe(result_df, use_container_width=True, hide_index=True)
        else:
            st.warning("No common numeric column name was found across the uploaded batch files.")

elif page == "Data & Export":
    st.header("Data & Export")
    if prod.empty:
        st.info("Upload production data to export the filtered production records.")
    else:
        st.write(f"Filtered production rows: **{len(prod):,}**")
        st.dataframe(prod, use_container_width=True, height=380)
        output = BytesIO()
        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            prod.to_excel(writer, sheet_name="Filtered Production", index=False)
            if not prod.empty:
                defect_cols = get_defect_columns(prod)
                if defect_cols:
                    p = prod[defect_cols].apply(pd.to_numeric, errors="coerce").fillna(0).sum().sort_values(ascending=False)
                    p.rename("Defect Qty").to_frame().to_excel(writer, sheet_name="Defect Summary")
        st.download_button(
            "Download Filtered Production Report (Excel)",
            data=output.getvalue(),
            file_name="Coating_Quality_Report.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    if measurement_entries:
        st.subheader("Uploaded measurement files")
        st.write(", ".join(name for name, _ in measurement_entries))

st.divider()
st.caption("Powered by Safwan | Coating Manufacturing Quality & Process Capability Dashboard")
