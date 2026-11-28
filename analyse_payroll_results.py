"""Create reproducible summaries, figures and a PDF from raw payroll CSV files."""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.backends.backend_pdf import PdfPages


REQUIRED = {
    "environment", "configuration", "workload_size", "repetition",
    "completed_employees", "expected_employees", "completion_rate_pct",
    "end_to_end_duration_s", "throughput_employees_per_s", "timed_out",
    "accepted",
}


def load_trials(input_dir: Path) -> pd.DataFrame:
    paths = sorted(input_dir.glob("*.csv"))
    if not paths:
        raise FileNotFoundError(f"No CSV files found in {input_dir}")
    frames = []
    for path in paths:
        frame = pd.read_csv(path)
        missing = REQUIRED - set(frame.columns)
        if missing:
            raise ValueError(f"{path} is missing columns: {', '.join(sorted(missing))}")
        frame["source_file"] = path.name
        frames.append(frame)
    data = pd.concat(frames, ignore_index=True)
    numeric = [
        "workload_size", "completed_employees", "expected_employees",
        "completion_rate_pct", "end_to_end_duration_s",
        "throughput_employees_per_s",
    ]
    for column in numeric:
        data[column] = pd.to_numeric(data[column], errors="coerce")
    data["valid_complete"] = (
        (data["accepted"].astype(str).str.lower() == "true")
        & (data["completed_employees"] == data["expected_employees"])
        & (data["timed_out"].astype(str).str.lower() != "true")
        & data["end_to_end_duration_s"].notna()
        & ~data["notes"].fillna("").str.contains("warmup", case=False)
    )
    return data


def make_summary(data: pd.DataFrame) -> pd.DataFrame:
    if "valid_complete" not in data:
        data = data.copy()
        data["valid_complete"] = (
            (data["accepted"].astype(str).str.lower() == "true")
            & (data["completed_employees"] == data["expected_employees"])
            & (data["timed_out"].astype(str).str.lower() != "true")
            & data["end_to_end_duration_s"].notna()
            & ~data["notes"].fillna("").str.contains("warmup", case=False)
        )
    valid = data[data["valid_complete"]].copy()
    if valid.empty:
        raise ValueError("No complete accepted trials are available for summary statistics.")
    grouped = valid.groupby(["environment", "configuration", "workload_size"], dropna=False)
    summary = grouped.agg(
        n=("end_to_end_duration_s", "count"),
        mean_completion_s=("end_to_end_duration_s", "mean"),
        median_completion_s=("end_to_end_duration_s", "median"),
        std_completion_s=("end_to_end_duration_s", "std"),
        min_completion_s=("end_to_end_duration_s", "min"),
        max_completion_s=("end_to_end_duration_s", "max"),
        iqr_completion_s=("end_to_end_duration_s", lambda x: x.quantile(.75) - x.quantile(.25)),
        mean_throughput=("throughput_employees_per_s", "mean"),
        median_throughput=("throughput_employees_per_s", "median"),
    ).reset_index()
    return summary.round(4)


def markdown_table(data: pd.DataFrame) -> str:
    headers = [str(column) for column in data.columns]
    separator = ["---"] * len(headers)
    rows = [headers, separator]
    rows.extend([[str(value) for value in row] for row in data.itertuples(index=False, name=None)])
    return "\n".join("| " + " | ".join(row) + " |" for row in rows)


def plot_lines(summary: pd.DataFrame, y: str, ylabel: str, title: str):
    fig, ax = plt.subplots(figsize=(8, 5))
    for (environment, configuration), group in summary.groupby(
        ["environment", "configuration"], dropna=False
    ):
        group = group.sort_values("workload_size")
        ax.plot(
            group["workload_size"], group[y],
            marker="o", label=f"{environment}/{configuration}",
        )
    ax.set(title=title, xlabel="Employees in batch", ylabel=ylabel)
    ax.grid(alpha=.25)
    ax.legend()
    fig.tight_layout()
    return fig


def generate(args: argparse.Namespace) -> None:
    data = load_trials(Path(args.input_dir))
    summary = make_summary(data)
    output = Path(args.output_dir)
    figures = output / "figures"
    output.mkdir(parents=True, exist_ok=True)
    figures.mkdir(parents=True, exist_ok=True)
    data.to_csv(output / "all_trials_with_validation.csv", index=False)
    summary.to_csv(output / "summary.csv", index=False)
    table_data = summary.rename(columns={
        "workload_size": "Batch size",
        "n": "Trials",
        "mean_completion_s": "Mean time (s)",
        "median_completion_s": "Median time (s)",
        "std_completion_s": "Std. dev. (s)",
        "min_completion_s": "Min (s)",
        "max_completion_s": "Max (s)",
        "mean_throughput": "Mean throughput (employees/s)",
    })[
        [
            "Batch size", "Trials", "Mean time (s)", "Median time (s)",
            "Std. dev. (s)", "Min (s)", "Max (s)",
            "Mean throughput (employees/s)",
        ]
    ].copy()
    table_data = table_data.round(4)
    (output / "summary.md").write_text(
        "# Payroll benchmark summary\n\n"
        "Only accepted, complete trials are included below. Failed and partial trials "
        "remain in `all_trials_with_validation.csv`.\n\n"
        + markdown_table(table_data),
        encoding="utf-8",
    )
    table_figure, table_axis = plt.subplots(figsize=(15, 2.8))
    table_axis.axis("off")
    table_axis.set_title(
        "Azure payroll benchmark: descriptive results (complete trials only)",
        pad=18,
        fontsize=13,
        fontweight="bold",
    )
    table = table_axis.table(
        cellText=table_data.astype(str).values,
        colLabels=table_data.columns,
        loc="center",
        cellLoc="center",
    )
    table.auto_set_font_size(False)
    table.set_fontsize(9)
    table.scale(1, 1.8)
    for cell in table.get_celld().values():
        cell.set_edgecolor("#b8c2cc")
    for (row, _), cell in table.get_celld().items():
        if row == 0:
            cell.set_facecolor("#1f4e79")
            cell.set_text_props(color="white", weight="bold")
    table_figure.tight_layout()
    table_figure.savefig(
        figures / "summary_table.png", dpi=220, bbox_inches="tight"
    )
    plt.close(table_figure)

    completion = plot_lines(
        summary, "mean_completion_s", "End-to-end completion time (seconds)",
        "Mean completion time by workload",
    )
    completion.savefig(figures / "completion_time.png", dpi=180)
    throughput = plot_lines(
        summary, "mean_throughput", "Throughput (employees/second)",
        "Mean throughput by workload",
    )
    throughput.savefig(figures / "throughput.png", dpi=180)

    variability, ax = plt.subplots(figsize=(8, 5))
    valid = data[data["valid_complete"]]
    valid.boxplot(
        column="end_to_end_duration_s", by="workload_size", ax=ax,
        grid=False, showmeans=True,
    )
    ax.set_title("Trial variability by workload")
    ax.set_xlabel("Employees in batch")
    ax.set_ylabel("End-to-end completion time (seconds)")
    variability.suptitle("")
    variability.tight_layout()
    variability.savefig(figures / "trial_variability.png", dpi=180)

    with PdfPages(output / "coursework_q3_results.pdf") as pdf:
        for figure in (completion, throughput):
            pdf.savefig(figure)
            plt.close(figure)
        table_fig, table_ax = plt.subplots(figsize=(14, 4.5))
        table_ax.axis("off")
        table_ax.set_title("Descriptive summary statistics (complete trials only)")
        pdf_table = table_ax.table(
            cellText=table_data.astype(str).values,
            colLabels=table_data.columns,
            loc="center",
            cellLoc="center",
            colWidths=[0.09, 0.08, 0.12, 0.12, 0.12, 0.09, 0.09, 0.20],
        )
        pdf_table.auto_set_font_size(False)
        pdf_table.set_fontsize(8)
        pdf_table.scale(1, 1.8)
        for cell in pdf_table.get_celld().values():
            cell.set_edgecolor("#b8c2cc")
        for (row, _), cell in pdf_table.get_celld().items():
            if row == 0:
                cell.set_facecolor("#1f4e79")
                cell.set_text_props(color="white", weight="bold")
        table_fig.tight_layout(pad=2)
        pdf.savefig(table_fig, bbox_inches="tight")
        plt.close(table_fig)
    print(f"Summary and PDF saved under {output}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--input-dir", default="experiment_results/raw")
    cli.add_argument("--output-dir", default="experiment_results/processed")
    generate(cli.parse_args())
