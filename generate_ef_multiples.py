#!/usr/bin/env python3
"""
Generate emission factors (EFs) and EF multiples from premise prospective LCA scenarios.

For each scenario (IAM model / pathway / year), this script:
1. Runs premise to produce a modified ecoinvent database
2. Exports the technosphere (A) and biosphere (B) matrices
3. Computes GWP100 emission factors for every activity via sparse linear algebra
4. Computes EF multiples (scenario EF / baseline EF)

The EF multiples are the primary output — they can be shared without distributing
copyrighted ecoinvent data.

Usage:
    python generate_ef_multiples.py                          # run all defaults
    python generate_ef_multiples.py --years 2030 2050        # specific years
    python generate_ef_multiples.py --skip-premise           # recompute EFs from existing matrices
    python generate_ef_multiples.py --models remind --pathways SSP1-NDC  # single scenario

See README_ef_multiples.md for full documentation.
"""

import argparse
import csv
import datetime
import gc
import os
import sys
import traceback
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.sparse import csc_matrix
from scipy.sparse.linalg import spsolve

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

SCRIPT_DIR = Path(__file__).resolve().parent

ECOSPOLD_DIR = SCRIPT_DIR / "ecoinvent_data" / "ecoinvent 3.11_cutoff_ecoSpold02" / "datasets"
SOURCE_VERSION = "3.11"
IAM_KEY = "tUePmX_S5B8ieZkkM7WUU2CnO8SmShwmAeWK9x2rTFo="

DEFAULT_YEARS = [2020, 2025, 2030, 2035, 2040, 2045, 2050]
DEFAULT_OUTPUT_DIR = SCRIPT_DIR / "output"
GWP_FILE = SCRIPT_DIR / "gwp100_ar6.csv"

# Curated model/pathway combinations. Edit this dict or override via CLI.
# To expand: add entries from premise's supported list in
# premise/iam_variables_mapping/constants.yaml
# Valid combinations must exist on Zenodo (record 19049274).
# Available REMIND pathways: SSP1-NPi, SSP1-PkBudg1000, SSP1-PkBudg650,
#   SSP2-NDC, SSP2-NPi, SSP2-PkBudg1000, SSP2-PkBudg650, SSP3-rollBack
# Available IMAGE pathways: SSP1-L, SSP1-M, SSP1-VLLO, SSP2-L, SSP2-M,
#   SSP2-VLHO, SSP3-H, SSP5-H
DEFAULT_SCENARIOS = {
    "remind": ["SSP1-PkBudg650", "SSP2-NDC"],
}


# ---------------------------------------------------------------------------
# GWP characterization factors
# ---------------------------------------------------------------------------

def load_gwp_factors(gwp_path: Path) -> dict:
    """Load GWP100 characterization factors from CSV.

    Returns a dict mapping lowercase flow_name -> GWP value.
    The CSV should have columns: flow_name, gwp100_kg_co2eq
    """
    factors = {}
    with open(gwp_path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            name = row["flow_name"].strip()
            gwp = float(row["gwp100_kg_co2eq"])
            factors[name.lower()] = gwp
    return factors


# ---------------------------------------------------------------------------
# Matrix I/O
# ---------------------------------------------------------------------------

def load_A_matrix(matrix_dir: Path):
    """Load technosphere matrix from premise CSV export.

    Returns a scipy CSC sparse matrix.
    """
    data = np.genfromtxt(
        matrix_dir / "A_matrix.csv", delimiter=";", skip_header=1
    )
    if data.ndim == 1:
        data = data.reshape(1, -1)

    activity_idx = data[:, 0].astype(int)
    product_idx = data[:, 1].astype(int)
    values = data[:, 2].copy()
    flip = data[:, -1].astype(bool)
    values[flip] *= -1

    n = max(activity_idx.max(), product_idx.max()) + 1
    return csc_matrix((values, (product_idx, activity_idx)), shape=(n, n))


def load_B_matrix(matrix_dir: Path, n_activities: int):
    """Load biosphere matrix from premise CSV export.

    Returns a scipy CSC sparse matrix.
    """
    data = np.genfromtxt(
        matrix_dir / "B_matrix.csv", delimiter=";", skip_header=1
    )
    if data.ndim == 1:
        data = data.reshape(1, -1)

    activity_idx = data[:, 0].astype(int)
    bio_idx = data[:, 1].astype(int)
    values = data[:, 2]

    n_bio = bio_idx.max() + 1
    return csc_matrix((values, (bio_idx, activity_idx)), shape=(n_bio, n_activities))


def load_A_index(matrix_dir: Path) -> dict:
    """Load A_matrix_index.csv. Returns {(name, ref_product, unit, location): index}."""
    indices = {}
    with open(matrix_dir / "A_matrix_index.csv", encoding="utf-8") as f:
        reader = csv.reader(f, delimiter=";")
        next(reader)
        for row in reader:
            indices[(row[0], row[1], row[2], row[3])] = int(row[4])
    return indices


def load_B_index(matrix_dir: Path) -> dict:
    """Load B_matrix_index.csv. Returns {(name, compartment, subcompartment, unit): index}."""
    indices = {}
    with open(matrix_dir / "B_matrix_index.csv", encoding="utf-8") as f:
        reader = csv.reader(f, delimiter=";")
        next(reader)
        for row in reader:
            indices[(row[0], row[1], row[2], row[3])] = int(row[4])
    return indices


# ---------------------------------------------------------------------------
# EF computation
# ---------------------------------------------------------------------------

def build_characterization_vector(b_index: dict, gwp_factors: dict) -> np.ndarray:
    """Build a characterization vector mapping biosphere flow indices to GWP100 values.

    Only matches flows in the 'air' compartment (GHG emissions to air).
    """
    n_bio = max(b_index.values()) + 1
    cf = np.zeros(n_bio)
    matched = 0
    for (name, compartment, _subcompartment, _unit), idx in b_index.items():
        if compartment.lower() != "air":
            continue
        if name.lower() in gwp_factors:
            cf[idx] = gwp_factors[name.lower()]
            matched += 1
    print(f"  Matched {matched} biosphere flows to GWP100 factors")
    return cf


def compute_emission_factors(A: csc_matrix, B: csc_matrix, cf: np.ndarray) -> np.ndarray:
    """Compute characterized emission factors for all activities.

    Uses the identity: EF = (cf^T @ B) @ A^{-1}
    Solved as: A^T @ ef = B^T @ cf
    """
    q = cf @ B  # (n_activities,) — characterized direct + indirect demand
    ef = spsolve(A.T.tocsc(), q)
    return ef


def compute_efs_for_directory(matrix_dir: Path, gwp_factors: dict) -> pd.DataFrame:
    """Compute emission factors from a set of exported matrices.

    Returns a DataFrame with columns: name, reference_product, unit, location, ef_gwp100
    """
    print(f"  Loading matrices from {matrix_dir}")
    A = load_A_matrix(matrix_dir)
    n = A.shape[0]
    B = load_B_matrix(matrix_dir, n)
    a_index = load_A_index(matrix_dir)
    b_index = load_B_index(matrix_dir)

    cf = build_characterization_vector(b_index, gwp_factors)
    print(f"  Computing emission factors ({n} activities)...")
    ef_values = compute_emission_factors(A, B, cf)

    rev_a_index = {v: k for k, v in a_index.items()}
    records = []
    for idx in range(n):
        if idx in rev_a_index:
            name, ref_product, unit, location = rev_a_index[idx]
            records.append({
                "name": name,
                "reference_product": ref_product,
                "unit": unit,
                "location": location,
                "ef_gwp100": ef_values[idx],
            })

    return pd.DataFrame(records)


# ---------------------------------------------------------------------------
# Premise runner
# ---------------------------------------------------------------------------

def run_premise_baseline(output_dir: Path, ecospold_dir: Path) -> Path:
    """Export the unmodified ecoinvent database as matrices (baseline)."""
    from premise import NewDatabase

    baseline_dir = output_dir / "matrices" / "baseline"
    if (baseline_dir / "A_matrix.csv").exists():
        print("Baseline matrices already exist, skipping.")
        return baseline_dir

    print("Generating baseline (unmodified ecoinvent) matrices...")
    ndb = NewDatabase(
        scenarios=[{"model": "remind", "pathway": "SSP2-NDC", "year": 2020}],
        source_type="ecospold",
        source_file_path=str(ecospold_dir),
        source_version=SOURCE_VERSION,
        key=IAM_KEY,
        use_cached_database=True,
        use_cached_inventories=True,
        quiet=True,
        generate_reports=False,
    )
    # Do NOT call update() — export the original database
    ndb.write_db_to_matrices(filepath=str(baseline_dir))
    gc.collect()
    print(f"Baseline matrices saved to {baseline_dir}")

    # The matrices end up in a subdirectory based on scenario name
    # Move them up if needed
    actual_dir = baseline_dir / "remind" / "SSP2-NDC" / "2020"
    if actual_dir.exists():
        for f in actual_dir.iterdir():
            f.rename(baseline_dir / f.name)
        # Clean up empty dirs
        (baseline_dir / "remind" / "SSP2-NDC" / "2020").rmdir()
        (baseline_dir / "remind" / "SSP2-NDC").rmdir()
        (baseline_dir / "remind").rmdir()

    return baseline_dir


def run_premise_scenario(
    model: str, pathway: str, year: int, output_dir: Path, ecospold_dir: Path
) -> Path:
    """Run premise for a single scenario and export matrices."""
    from premise import NewDatabase

    matrix_dir = output_dir / "matrices" / model / pathway / str(year)
    if (matrix_dir / "A_matrix.csv").exists():
        print(f"  Matrices already exist for {model}/{pathway}/{year}, skipping premise.")
        return matrix_dir

    print(f"  Running premise for {model}/{pathway}/{year}...")
    ndb = NewDatabase(
        scenarios=[{"model": model, "pathway": pathway, "year": year}],
        source_type="ecospold",
        source_file_path=str(ecospold_dir),
        source_version=SOURCE_VERSION,
        key=IAM_KEY,
        use_cached_database=True,
        use_cached_inventories=True,
        quiet=True,
        generate_reports=False,
    )
    ndb.update()
    ndb.write_db_to_matrices(filepath=str(output_dir / "matrices"))
    gc.collect()
    return matrix_dir


# ---------------------------------------------------------------------------
# Scenario log
# ---------------------------------------------------------------------------

def init_log(output_dir: Path) -> Path:
    log_path = output_dir / "scenario_log.csv"
    if not log_path.exists():
        with open(log_path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["timestamp", "model", "pathway", "year", "status", "error"])
    return log_path


def log_result(log_path: Path, model: str, pathway: str, year: int, status: str, error: str = ""):
    with open(log_path, "a", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            datetime.datetime.now().isoformat(),
            model, pathway, year, status,
            error.replace("\n", " ")[:500],
        ])


# ---------------------------------------------------------------------------
# EF multiples
# ---------------------------------------------------------------------------

def compute_ef_multiples(
    baseline_ef: pd.DataFrame,
    scenario_efs: dict,
    output_dir: Path,
):
    """Compute EF multiples and save combined output.

    scenario_efs: dict mapping scenario_label -> DataFrame with ef_gwp100
    """
    ef_dir = output_dir / "emission_factors"
    ef_dir.mkdir(parents=True, exist_ok=True)
    mult_dir = output_dir / "ef_multiples"
    mult_dir.mkdir(parents=True, exist_ok=True)

    baseline_ef.to_parquet(ef_dir / "baseline_ef_gwp100.parquet", index=False)

    key_cols = ["name", "reference_product", "unit", "location"]
    combined = baseline_ef[key_cols + ["ef_gwp100"]].copy()
    combined = combined.rename(columns={"ef_gwp100": "baseline_ef"})

    for label, df in scenario_efs.items():
        df.to_parquet(ef_dir / f"{label}_ef_gwp100.parquet", index=False)

        merged = combined.merge(
            df[key_cols + ["ef_gwp100"]].rename(columns={"ef_gwp100": f"{label}_ef"}),
            on=key_cols,
            how="outer",
        )
        with np.errstate(divide="ignore", invalid="ignore"):
            merged[f"{label}_multiple"] = merged[f"{label}_ef"] / merged["baseline_ef"]
        merged[f"{label}_multiple"] = merged[f"{label}_multiple"].replace(
            [np.inf, -np.inf], np.nan
        )
        combined = merged

    combined.to_parquet(mult_dir / "ef_multiples_gwp100.parquet", index=False)
    combined.to_csv(mult_dir / "ef_multiples_gwp100.csv", index=False)
    print(f"\nEF multiples saved to {mult_dir}")
    print(f"  {len(combined)} activities, {len(scenario_efs)} scenarios")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Generate emission factors and EF multiples from premise.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--models", nargs="+", default=None,
        help="IAM models to run (default: from DEFAULT_SCENARIOS in script)",
    )
    parser.add_argument(
        "--pathways", nargs="+", default=None,
        help="IAM pathways to run (applied to all specified models)",
    )
    parser.add_argument(
        "--years", nargs="+", type=int, default=None,
        help=f"Years to run (default: {DEFAULT_YEARS})",
    )
    parser.add_argument(
        "--output-dir", type=Path, default=None,
        help=f"Output directory (default: {DEFAULT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "--gwp-file", type=Path, default=None,
        help=f"Path to GWP characterization factors CSV (default: {GWP_FILE})",
    )
    parser.add_argument(
        "--skip-premise", action="store_true",
        help="Skip premise runs; recompute EFs from existing matrices in output dir",
    )
    parser.add_argument(
        "--ecospold-dir", type=Path, default=None,
        help=f"Path to ecoinvent datasets directory (default: {ECOSPOLD_DIR})",
    )

    args = parser.parse_args()

    output_dir = args.output_dir or DEFAULT_OUTPUT_DIR
    output_dir.mkdir(parents=True, exist_ok=True)

    gwp_path = args.gwp_file or GWP_FILE
    gwp_factors = load_gwp_factors(gwp_path)
    print(f"Loaded {len(gwp_factors)} GWP100 characterization factors")

    years = args.years or DEFAULT_YEARS

    ecospold_dir = args.ecospold_dir or ECOSPOLD_DIR

    # Build scenario list
    if args.models:
        if args.pathways:
            scenarios = {m: args.pathways for m in args.models}
        else:
            scenarios = {m: DEFAULT_SCENARIOS.get(m, []) for m in args.models}
    else:
        scenarios = DEFAULT_SCENARIOS

    total = sum(len(pw) for pw in scenarios.values()) * len(years)
    print(f"\nScenarios to process: {total} ({sum(len(pw) for pw in scenarios.values())} model/pathway combos x {len(years)} years)")

    # Phase 1: Generate matrices
    log_path = init_log(output_dir)
    scenario_efs = {}

    if not args.skip_premise:
        baseline_dir = run_premise_baseline(output_dir, ecospold_dir)
    else:
        baseline_dir = output_dir / "matrices" / "baseline"
        if not (baseline_dir / "A_matrix.csv").exists():
            print(f"ERROR: No baseline matrices found at {baseline_dir}")
            print("Run without --skip-premise first.")
            sys.exit(1)

    # Compute baseline EFs
    print("\nComputing baseline emission factors...")
    baseline_ef = compute_efs_for_directory(baseline_dir, gwp_factors)
    print(f"  Baseline: {len(baseline_ef)} activities")

    # Phase 2: Run scenarios
    done = 0
    for model, pathways in scenarios.items():
        for pathway in pathways:
            for year in years:
                done += 1
                label = f"{model}_{pathway}_{year}"
                print(f"\n[{done}/{total}] Processing {model}/{pathway}/{year}")

                try:
                    if not args.skip_premise:
                        matrix_dir = run_premise_scenario(model, pathway, year, output_dir, ecospold_dir)
                    else:
                        matrix_dir = output_dir / "matrices" / model / pathway / str(year)
                        if not (matrix_dir / "A_matrix.csv").exists():
                            print(f"  WARNING: No matrices found at {matrix_dir}, skipping")
                            log_result(log_path, model, pathway, year, "SKIPPED", "No matrices found")
                            continue

                    ef_df = compute_efs_for_directory(matrix_dir, gwp_factors)
                    scenario_efs[label] = ef_df
                    log_result(log_path, model, pathway, year, "SUCCESS")
                    print(f"  Done: {len(ef_df)} activities")
                except Exception as e:
                    tb = traceback.format_exc()
                    print(f"  FAILED: {e}")
                    log_result(log_path, model, pathway, year, "FAILED", str(e))
                    continue

    # Phase 3: Compute multiples
    if scenario_efs:
        print(f"\nComputing EF multiples for {len(scenario_efs)} scenarios...")
        compute_ef_multiples(baseline_ef, scenario_efs, output_dir)
    else:
        print("\nNo scenarios completed successfully. No EF multiples to compute.")

    print(f"\nLog: {log_path}")
    print("Done.")


if __name__ == "__main__":
    main()
