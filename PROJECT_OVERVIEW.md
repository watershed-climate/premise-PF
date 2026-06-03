# Prospective Emission Factor Multiples for Product Footprints

## Goal

Generate **emission factor (EF) multiples** from prospective Life Cycle Assessment (LCA) scenarios to use in **Product Footprints (PFs)**.

EF multiples represent how much an activity's carbon footprint changes under a future scenario compared to today's baseline. For example, a multiple of 0.7 for electricity production under an aggressive decarbonisation scenario means that activity's GWP is projected to be 30% lower than its current ecoinvent value.

These multiples let us adjust existing product footprints to reflect future supply chain changes (e.g., grid decarbonisation, cleaner steel production, fuel switching) without needing to run full LCA calculations from scratch.

### Why multiples instead of absolute emission factors?

Ecoinvent data is copyrighted. By distributing *ratios* rather than absolute values, we can share scenario-adjusted results without redistributing the underlying ecoinvent database.

## Non-Goals

- **Production-ready tooling**: This is an analytical pipeline, not a production service. It runs on a single machine and produces static output files.
- **Comprehensive LCIA coverage**: We currently compute GWP100 only. Other impact categories (acidification, eutrophication, etc.) would require additional characterization factors.
- **Custom scenario modelling**: We use premise's built-in IAM scenarios. Custom user-defined scenarios are supported by premise but not by this pipeline.
- **Uncertainty analysis**: The pipeline computes deterministic point estimates only.

## How Premise Works

[Premise](https://github.com/polca/premise) is an open-source Python tool that modifies ecoinvent LCA databases to reflect future technology and energy system changes projected by **Integrated Assessment Models (IAMs)**.

In brief:
1. It loads an ecoinvent database (25,000+ activities covering global supply chains)
2. It applies modifications based on IAM scenario data — for example, changing the electricity mix in each region to match REMIND's projection for SSP2-NDC in 2030
3. The modifications cover ~20 sectors: electricity, steel, cement, fuels, batteries, heat, transport, emissions, carbon removal, and more
4. The output is a complete modified ecoinvent database that can be used for LCA

For a full explanation, see the [premise documentation](https://premise.readthedocs.io/) and [GitHub repository](https://github.com/polca/premise).

### IAM Scenarios

Premise supports several IAMs, each offering different climate policy scenarios:

| Model | Description | Example Pathways |
|-------|-------------|------------------|
| REMIND | Regionalized Model of Investment and Development | SSP2-NDC, SSP2-PkBudg650, SSP1-NPi |
| IMAGE | Integrated Model to Assess the Global Environment | SSP2-M, SSP1-L, SSP5-H |
| MESSAGE | MESSAGEix-GLOBIOM-GAINS | SSP2-L, SSP2-M, SSP5-LO |
| REMIND-EU | European-focused REMIND variant | SSP2-NDC, SSP2-PkBudg650 |
| TIAM-UCL | TIMES Integrated Assessment Model | SSP2-RCP19, SSP2-RCP26 |

Each scenario is defined by a **Shared Socioeconomic Pathway (SSP)** and a **climate policy ambition level** (e.g., NDC = Nationally Determined Contributions, PkBudg650 = peak carbon budget of 650 GtCO2).

## How to Run

### Prerequisites

- Python 3.11+
- Ecoinvent 3.11 cutoff ecoSpold02 files in `ecoinvent_data/ecoinvent 3.11_cutoff_ecoSpold02/datasets/`
- Dependencies: `pip install premise bw2data bw2io bw2calc bw_processing scipy pandas numpy`

### Quick Start

```bash
# Run the default configuration (REMIND SSP1-PkBudg650 + SSP2-NDC, years 2020-2050)
python3.11 generate_ef_multiples.py

# Run a single scenario for quick testing (~5 minutes)
python3.11 generate_ef_multiples.py --models remind --pathways SSP2-NDC --years 2030

# Recompute EFs from already-exported matrices (skip the slow premise step)
python3.11 generate_ef_multiples.py --skip-premise
```

### Output

Results are saved in `output/`:
- `ef_multiples/ef_multiples_gwp100.csv` — the main deliverable, containing EF multiples for all activities and scenarios
- `emission_factors/` — absolute emission factors per scenario (in parquet format)
- `matrices/` — raw technosphere and biosphere matrices (large, can be deleted after EF computation)
- `scenario_log.csv` — log of which scenarios succeeded or failed

### Extending to More Scenarios

Edit `DEFAULT_SCENARIOS` in `generate_ef_multiples.py` or use CLI flags:

```bash
python3.11 generate_ef_multiples.py --models remind image --pathways SSP2-NDC SSP2-M --years 2030 2050
```

Check `gwp100_ar6.csv` for available GWP characterization factors, and `premise/iam_variables_mapping/constants.yaml` for all supported model/pathway combinations. Note: not all combinations exist on Zenodo — the script will log failures and continue.

## Limitations

1. **GWP100 only**: The pipeline uses IPCC AR6 GWP100 characterization factors. Other impact categories require creating a new characterization factor CSV and are not currently supported out of the box.

2. **Biogenic carbon**: Carbon dioxide (non-fossil) is assigned GWP = 0 in our characterization. The `premise_gwp` package offers alternative accounting for biogenic CO2 and hydrogen emissions, but is not integrated here.

3. **New activities**: Premise adds new activities to ecoinvent (e.g., hydrogen production, DACCS). These activities have no baseline EF, so their multiple is reported as NaN. Their absolute EFs are available in the per-scenario output files.

4. **Activity matching**: EF multiples are matched by (name, reference_product, unit, location) tuple. If premise modifies an activity's name or location, it may not match its baseline counterpart.

5. **Runtime**: Each scenario takes ~3 minutes (after initial ecoinvent extraction, which takes ~2 minutes the first time). Running all available scenarios across 7 time periods takes several hours.

6. **Memory**: Each premise run uses ~2GB of RAM. The script runs scenarios sequentially and calls garbage collection between runs.

7. **Matrix size**: Exported matrices are ~50-100 MB each. Running many scenarios generates significant disk usage.

8. **Scenario availability**: Not all model/pathway combinations listed in `constants.yaml` are available for download from Zenodo. The script logs 404 errors and continues.

9. **Deterministic only**: No uncertainty propagation — EFs are point estimates from the deterministic technosphere and biosphere matrices.

10. **Ecoinvent version**: Currently hardcoded to ecoinvent 3.11 cutoff. Changing versions requires updating `SOURCE_VERSION` and potentially the GWP characterization factor mappings.
