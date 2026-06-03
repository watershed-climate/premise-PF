# Generating Emission Factor Multiples from Premise

This script runs [premise](https://github.com/polca/premise) prospective LCA scenarios against ecoinvent and produces **emission factor (EF) multiples** — the ratio of future scenario EFs to baseline (unmodified ecoinvent) EFs. These multiples can be distributed without sharing copyrighted ecoinvent data.

## Prerequisites

- Python 3.9+
- premise installed (`pip install premise`)
- ecoinvent 3.11 cutoff ecoSpold02 files in `ecoinvent_data/ecoinvent 3.11_cutoff_ecoSpold02/datasets/`
- scipy, pandas, numpy (installed with premise)

## Quick Start

```bash
# Run with defaults (REMIND model, SSP1-NDC + SSP5-Base, years 2020-2050)
python generate_ef_multiples.py

# Single scenario smoke test (~3 minutes)
python generate_ef_multiples.py --models remind --pathways SSP1-NDC --years 2030
```

## CLI Options

| Option | Description | Default |
|--------|-------------|---------|
| `--models` | IAM models to run | `remind` |
| `--pathways` | Pathways (applied to all models) | `SSP1-PkBudg650 SSP2-NDC` |
| `--years` | Years to compute | `2020 2025 2030 2035 2040 2045 2050` |
| `--output-dir` | Output directory | `./output` |
| `--gwp-file` | GWP characterization factors CSV | `./gwp100_ar6.csv` |
| `--skip-premise` | Skip premise runs, recompute EFs from existing matrices | off |
| `--ecospold-dir` | Path to ecoinvent datasets directory | `./ecoinvent_data/.../datasets` |

## Output Structure

```
output/
  matrices/
    baseline/                    # Unmodified ecoinvent
    remind/SSP1-NDC/2030/        # Per-scenario matrices
    ...
  emission_factors/
    baseline_ef_gwp100.parquet
    remind_SSP1-NDC_2030_ef_gwp100.parquet
    ...
  ef_multiples/
    ef_multiples_gwp100.parquet  # All scenarios combined
    ef_multiples_gwp100.csv
  scenario_log.csv               # Success/failure log
```

### EF Multiples Table Format

| Column | Description |
|--------|-------------|
| `name` | Ecoinvent activity name |
| `reference_product` | Reference product |
| `unit` | Unit of reference product |
| `location` | Geographic location |
| `baseline_ef` | Baseline GWP100 emission factor (kg CO2eq per unit) |
| `{model}_{pathway}_{year}_ef` | Scenario emission factor |
| `{model}_{pathway}_{year}_multiple` | Ratio: scenario EF / baseline EF |

A multiple of 1.5 means the activity's carbon footprint is 50% higher in that scenario than in baseline ecoinvent. A multiple of 0.7 means 30% lower.

## How It Works

1. **Baseline**: Loads ecoinvent via premise without applying scenario modifications, exports the technosphere (A) and biosphere (B) matrices
2. **Scenarios**: For each model/pathway/year, runs `premise.NewDatabase.update()` to apply IAM scenario modifications, then exports modified matrices
3. **EF computation**: For each matrix set, solves `A^T * ef = B^T * cf` where `cf` is the GWP100 characterization vector. This computes the full life-cycle emission factor for every activity in a single sparse linear solve.
4. **Multiples**: Divides scenario EFs by baseline EFs

## Adding Scenarios

Edit the `DEFAULT_SCENARIOS` dict in `generate_ef_multiples.py`:

```python
DEFAULT_SCENARIOS = {
    "remind": ["SSP1-NDC", "SSP5-Base", "SSP2-PkBudg500"],
    "image": ["SSP2-M", "SSP1-L"],
    "message": ["SSP2-NDC"],
}
```

Or use CLI flags: `--models remind image --pathways SSP2-Base SSP2-NDC`

See `premise/iam_variables_mapping/constants.yaml` for all supported models and pathways.

## Changing LCIA Method

This script uses GWP100 from IPCC AR6. To use a different method:

1. Create a new CSV with columns `flow_name,gwp100_kg_co2eq` (the column name doesn't matter for the value column — only its position)
2. Map ecoinvent biosphere flow names (from `premise/data/utils/export/flows_biosphere_311.csv`) to your chosen characterization factors
3. Pass `--gwp-file your_method.csv`

For biogenic CO2 accounting, consider the [`premise_gwp`](https://github.com/polca/premise_gwp) package.

## Runtime Estimates

- ~3 minutes per scenario (model/pathway/year combination)
- First run downloads IAM data from Zenodo (~1 min extra)
- Subsequent runs use cached ecoinvent database and inventories
- Default config (2 pathways x 7 years = 14 scenarios): ~45 minutes
- Matrix files: ~50-100 MB per scenario

## Troubleshooting

- **`FileNotFoundError` for ecospold**: Check `--ecospold-dir` points to the `datasets/` directory
- **`ValueError: key must be 44 bytes`**: The IAM decryption key in the script is correct for premise's bundled scenarios
- **Scenario failures**: Check `scenario_log.csv` — some model/pathway combinations may not exist
- **Memory issues**: Each premise run uses ~2GB. The script calls `gc.collect()` between scenarios
- **Recomputing EFs without re-running premise**: Use `--skip-premise` to recompute from existing exported matrices
