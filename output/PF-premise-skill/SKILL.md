---
name: production-graph:premise-ef-adjustment
description: Use when the user asks to apply premise/IAM scenario multipliers to a production graph, project emission factors forward using SSP/RCP scenarios, or adjust ecoinvent nodes for future energy system pathways (e.g., SSP2-NDC 2030, remind scenarios). Applies prospective emission factor multipliers from a bundled CSV to matching ecoinvent nodes.
---

# Premise EF Multiplier Adjustment

Apply prospective emission factor multipliers from the premise framework to ecoinvent nodes in the active production graph. The multipliers represent how emission factors change under future energy/climate scenarios (e.g., SSP2-NDC 2030 from the REMIND model).

## Input file

The EF multiples CSV is bundled at `files/input/ef_multiples_gwp100.csv` relative to the workspace root. Copy it there from the skill directory before writing the codemod.

Columns:
- `name` — ecoinvent activity name
- `reference_product` — ecoinvent reference product
- `unit` — ecoinvent unit
- `location` — ecoinvent geography code
- `baseline_ef` — baseline emission factor (kgCO2e per unit)
- `{scenario}_ef` — projected emission factor under the scenario
- `{scenario}_multiple` — ratio of projected EF to baseline EF (the multiplier to apply)

The scenario column prefix is configurable. Default: `remind_SSP2-NDC_2030`. When the user specifies a scenario, use the corresponding `{scenario}_multiple` column. If the user doesn't specify, ask which scenario to use — list the available scenario columns from the CSV header (any column ending in `_multiple`).

## Codemod structure

Write a single codemod file `premise-ef-adjustment.codemod.ts` and a `root.ts` that imports and runs it. The codemod receives an `EditProductionGraphState` and returns a modified one.

### Step 1: Parse the CSV into lookup maps

Read the CSV with `fs.readFileSync`. Parse it manually — do not import external CSV libraries. Handle quoted fields containing commas correctly.

Build two lookup maps from the CSV:
- **Exact map**: key = `lowercase(name)|lowercase(reference_product)|lowercase(unit)|lowercase(location)` → `{ multiple, baselineEf, scenarioEf }`
- **Fallback map**: key = `lowercase(name)|lowercase(reference_product)|lowercase(unit)` → `{ multiple, baselineEf, scenarioEf }` (for geography-agnostic matching when exact match fails)

For the fallback map, if multiple rows share the same name+product+unit but differ by location, average their multipliers.

#### Unit normalization

The production graph uses abbreviated unit names (e.g., `kg`, `kWh`, `MJ`) while the CSV uses full ecoinvent unit names (e.g., `kilogram`, `kilowatt hour`, `megajoule`). Normalize graph units to CSV format before building match keys.

```typescript
const UNIT_NORMALIZATION: Record<string, string> = {
  kg: 'kilogram',
  kwh: 'kilowatt hour',
  mj: 'megajoule',
  m3: 'cubic meter',
  m: 'meter',
  m2: 'square meter',
  'metric ton*km': 'ton kilometer',
};

function normalizeUnit(unit: string): string {
  const lower = unit.toLowerCase();
  return UNIT_NORMALIZATION[lower] ?? lower;
}
```

When building the match key from a node's `ecoinventUnit`, always pass it through `normalizeUnit()` first. The CSV units are already in full ecoinvent format and do not need normalization.

### Step 2: Match and apply multipliers

Iterate all nodes in `state.graph.nodes`. For each node:

1. **Filter to ecoinvent nodes**: skip if `node.sourceAuthority !== 'ecoinvent'`
2. **Skip null EF nodes**: skip if `node.ecoinventEmissionsFactor === null`
3. **Skip negative EF nodes**: skip if `node.ecoinventEmissionsFactor < 0` (waste treatment credits — scaling these inverts the credit direction). Track these for reporting.
4. **Skip zero-emission nodes**: skip if `node.emissionsKgco2e === 0` or `node.emissionsKgco2e === null`
5. **Build match key** from the node's ecoinvent metadata:
   - `node.ecoinventActivity` ↔ CSV `name`
   - `node.ecoinventReferenceProductName` ↔ CSV `reference_product`
   - `node.ecoinventUnit` ↔ CSV `unit`
   - `node.ecoinventGeography` ↔ CSV `location`
6. **Attempt match**: try exact 4-field key first, then fall back to 3-field key (without geography). If no match, track as unmatched and skip.
7. **Apply the multiplier** using the approach below.

### Step 3: Apply emissions reduction

For each matched node, apply the multiplier using `setFlagFieldValue` on the E&I (energy & industrial) component in `adjust_total` mode. This preserves LUC and LM values while adjusting total emissions.

```typescript
const multiple = matchedRow.multiple; // e.g. 0.81 means ~19% reduction
const totalEmissions = node.emissionsKgco2e;
const oldEI = node.energyIndustrialGhgEmissionsKgco2e ?? 0;
const oldLUC = node.landUseChangeGhgEmissionsKgco2e ?? 0;
const oldLM = node.landManagementExclBiogenicCo2Kgco2e ?? 0;

const targetDelta = totalEmissions * (multiple - 1); // negative for reductions
let newEI = oldEI + targetDelta;

if (newEI >= 0) {
  // Normal case: E&I absorbs the full reduction
  state = setFlagFieldValue(state, node.identifier,
    'energyIndustrialGhgEmissionsKgco2e', newEI, 'adjust_total');
} else {
  // E&I would go negative — cap at 0 and distribute remainder to LUC/LM
  const remainder = Math.abs(newEI); // excess reduction after zeroing E&I
  state = setFlagFieldValue(state, node.identifier,
    'energyIndustrialGhgEmissionsKgco2e', 0, 'adjust_total');

  // Distribute remainder proportionally across LUC and LM
  const lucLmTotal = oldLUC + oldLM;
  if (lucLmTotal > 0) {
    const lucShare = oldLUC / lucLmTotal;
    const lmShare = oldLM / lucLmTotal;
    const newLUC = Math.max(0, oldLUC - remainder * lucShare);
    const newLM = Math.max(0, oldLM - remainder * lmShare);
    state = setFlagFieldValue(state, node.identifier,
      'landUseChangeGhgEmissionsKgco2e', newLUC, 'adjust_total');
    state = setFlagFieldValue(state, node.identifier,
      'landManagementExclBiogenicCo2Kgco2e', newLM, 'adjust_total');
  }
}
```

### Step 4: Reporting

After processing all nodes, log a summary to console:

```
=== Premise EF Adjustment Summary ===
Scenario: {scenario name}
Total nodes in graph: {count}
Ecoinvent nodes: {count}
  Matched (exact): {count}
  Matched (fallback/geo-agnostic): {count}
  Unmatched: {count}
  Skipped (negative EF): {count}
  Skipped (zero emissions): {count}

Matched nodes detail:
  {node.name} | {ecoinventActivity} | {geography} | multiple={multiple} | old_emissions={old} | delta={delta}
  ...

Unmatched ecoinvent nodes:
  {node.name} | {ecoinventActivity} | {ecoinventReferenceProductName} | {ecoinventGeography}
  ...
```

## root.ts template

```typescript
import { type EditProductionGraphState } from '@watershed/product-footprints/sandboxAgentApi';
import applyPremiseMultipliers from './premise-ef-adjustment.codemod';

export default async function root(state: EditProductionGraphState): Promise<EditProductionGraphState> {
  return applyPremiseMultipliers(state);
}
```

## CSV parsing helper

The CSV contains quoted fields with commas. Use this parsing approach:

```typescript
function parseCsvLine(line: string): string[] {
  const fields: string[] = [];
  let current = '';
  let inQuotes = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (ch === '"') {
      inQuotes = !inQuotes;
    } else if (ch === ',' && !inQuotes) {
      fields.push(current.trim());
      current = '';
    } else {
      current += ch;
    }
  }
  fields.push(current.trim());
  return fields;
}
```

## Edge cases

- **Multiplier of 1.0**: no change needed — skip the node (avoid unnecessary edits).
- **Multiplier > 1.0**: emissions increase — this is valid (some processes get dirtier under certain scenarios). Apply normally.
- **Node appears multiple times in graph**: each instance is a separate node with its own identifier. Apply the multiplier to each independently.
- **Duplicate CSV matches on fallback**: when falling back to geography-agnostic matching and multiple CSV rows match, use the average of their multipliers.

## Execution

After writing the codemod files, run the `execute-codemods` skill to typecheck and execute them. The executor will:
1. Typecheck the codemod
2. Run root.ts against each loaded graph
3. Recalculate emissions and output amounts (the solver handles cumulative propagation)
4. Save the modified graph and generate a report
