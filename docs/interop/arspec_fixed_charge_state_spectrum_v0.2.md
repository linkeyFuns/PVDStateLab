# Fixed-charge-state spectrum protocol v0.2 (PVD -> read-only ArSpecTwin)

## Scope

This protocol lets PVDPlasmaTwin request an Ar I / Ar II fixed-charge-state thin-line spectrum from the local ArSpecTwin dataset without importing or modifying the ArSpecTwin repository. Background ions in mixed Ar-Al/Cu states are preserved in the charge ledger but are **not** solved as metal CR and produce **no** metal spectral lines. The effective lumped `Ar*` pool is never mapped to a real spectroscopic level.

## Request (`arspec_cr_request` 0.2.0)

- `request_content_sha256`: SHA-256 of canonical JSON (sorted keys, compact separators, UTF-8, `allow_nan=False`) excluding only this field.
- Each record contains:
  - existing targets (`ar_ground_m3`, `ar_ion_m3`, `ar_star_effective_lumped_m3`, `total_ar_m3`), Te, true `electron_density_m3`;
  - `charge_ledger_m3`: `ion_densities_m3` for **all** state ions, `ion_charge_densities_m3`, `ion_charges`, `total_ion_charge_density_m3`, `electron_density_m3`, `charge_neutrality_relative_error`, `includes_all_state_ions=true`, `ar_star_in_charge_ledger=false`;
  - `background_ion_densities_m3` and `background_ion_charge_density_m3` for non-Ar+ ions (e.g. `Al+`, `Cu+`);
  - `background_policy="inactive_background_ions_preserved_not_solved_metal_cr_excluded"`, `metal_cr_included=false`.
- Request validation rejects non-finite JSON numbers, mismatched total Ar, `Ar*` declared spectroscopic, missing/mismatched complete ion ledger, and metal CR inclusion.

## Response (`arspec_fixed_charge_state_spectrum` 0.2.0)

Produced by `scripts/arspec_fixed_charge_state_consumer.py` run with the ArSpecTwin venv against local assets. Legacy `0.1.0` responses remain readable by `validate_spectral_charge_state_consistency`.

Key v0.2 fields:

| Field | Meaning |
|---|---|
| `request_content_sha256`, `request_id`, `source_state_id`, `request_record_index`, `record_time_s`, `record_zone_id` | Request identity echoed for verification |
| `data_version` | `model_id`, `dataset_sha256`, `temperature_policy`, `consumer_version`, `request_schema_version` |
| `applicability` | declared wavelength range, LOS, `validity_domain` (or `null` if dataset declares none), `domain_status`, warnings, simulation-only / no experimental validation flags |
| `input_targets_m3` | ArI/ArII/ArIII/total Ar targets |
| `species_totals_m3` | Solved ArI/ArII/ArIII totals |
| `ar_charge_density_m3`, `background_ion_charge_density_m3`, `charge_density_m3` | Ar-only, background-only and total ion charge densities vs true `ne` |
| `charge_ledger_m3` | Complete ion ledger with every state ion preserved |
| `constraint_residuals` | Species total minus imposed target; tolerance and relative residuals |
| `equilibrium_residuals` | Full reduced Ar I/II matrix residual on non-constraint balance rows only |
| `replaced_equilibrium_equations` | Replaced row indices, $A p$ balance residual and external source/sink $S_{ext}=-A p$ (with $Ap+S_{ext}=0$), explicitly distinct from constraint residuals |
| `solver_acceptance` | Legacy six flags plus request-identity, data-version, applicability, complete-ledger, constraint/equilibrium residuals and source/sink distinction flags |

## Validation rules (`validate_spectral_charge_state_consistency`)

- Rejects `NaN`/`Infinity` and non-finite numeric values recursively.
- Verifies request identity, data version and applicability domain; rejects out-of-domain states, missing applicability and malformed `validity_domain` (must be a non-empty mapping of supported axes (`electron_temperature_eV`, `electron_density_m3`) to finite positive ascending `[lo, hi]` bounds, with at least one valid axis and status consistent with in-domain/out-of-domain); requires explicit warning when validity domain is undeclared.
- Preserves true `ne`: total charge ledger (Ar ions + background ions) must close to `electron_density_m3` within `rel_tol=1e-6`; pure-Ar `Ar+ == ne` is a special case, not imposed on mixed backgrounds. Ledger requires `ion_charges` and `ion_charge_densities_m3` matching `ion_densities_m3` key sets, canonical integer charges (`z_i n_i`), canonical `charge_neutrality_relative_error` matching recomputation, matching `ar_charge_density_m3` / `background_ion_charge_density_m3`, the exact background policy string, and top-level/canonical ledger consistency; legacy `relative_error_to_true_ne` is rejected.
- Requires `replaced_equilibrium_equations.removed_row_external_source_m3_s` to contain exactly `ArI` and `ArII`, each equal to the corresponding `external_source_sink_term_S_m3_s` within tolerance.
- Enforces exact Ar I / Ar II particle totals, non-negative populations, exact line species identifiers (`ArI`/`ArII` only, no `ArIII` lines), key lines for both Ar I and Ar II, and line wavelengths inside the declared range.
- Requires consistency between declared and recomputed constraint/equilibrium/source-sink quantities and acceptance flags.

## Phase 16C extension (`eedf` protocol `phase16c_v1` and content fingerprints)

Additive request/response fields introduced by Phase 16C (schema remains `0.2.0`):

- Request top-level `eedf`: `protocol_version="phase16c_v1"`, `representation` in `scalar_mean_temperature_only` / `tabulated_eedf` / `two_group_effective` / `tabulated_eedf_plus_two_group_effective`, boolean support flags (`tabulated_eedf_available`, `tabulated_eedf_real_support`, `electron_groups_available`, `electron_groups_real_support`, `scalar_mean_electron_temperature_available`, `mean_temperature_approximation_is_real_eedf_support=false`), `electron_groups_model`, `real_support_distinction`, and `handling` (`mean_temperature_approx_requires_explicit_policy=true`, `silent_electron_group_ignoring_forbidden=true`, `eedf_protocol_version="phase16c_v1"`). Each record echoes availability/real-support fields and actual `electron_groups` when present. A representation contradicting support flags or actual data is rejected.
- Consumer policies (pipeline/CLI/Workbench): `auto_strict` (default; scalar mean temperature allowed and marked as approximation, real EEDF/electron groups require non-silent handling), `acknowledged_mean_temperature_approximation`, `require_tabulated_eedf`, `require_two_group_effective`. The consumer script refuses unsupported/mismatched policies; responses must echo `eedf_protocol` (`request_protocol_version`, `representation`, boolean support fields, `policy`, handling flags and warnings) and cannot silently ignore electron groups. Legacy (pre-`phase16c_v1`) requests with `eedf.available=true` also refuse `auto_strict` and `require_tabulated_eedf`/`require_two_group_effective` (the consumer does not truly consume tabulated EEDF/two-group support); only explicit `acknowledged_mean_temperature_approximation` succeeds and must emit approximation warnings, which consistency validation also checks for legacy responses.
- Request/response `fingerprints` (schema `pvdplasmatwin_content_fingerprints_v1`): package code, model asset/content version, external ArSpecTwin code, canonical config, dataset content, consumer-script and request content SHA-256 digests plus `model_id`, `dataset_sha256_actual/declared/verified`, relative dataset path. A specified `model_id` is resolved only inside `asset_root` (absolute paths and `..` traversal rejected); a missing model returns `asset_kind="model_missing"`, `asset_present=false` and no content hash instead of hashing the asset root or substituting `model_id` as version. Response `data_version` echoes consumer-script hash and dataset verification; stale or mismatched fingerprints are rejected. The pipeline recomputes local fingerprints on every response validation, and external-consumer/batch cache keys include all fingerprints.
- `contract_test` uses explicit non-physical policy `contract_test_synthetic_not_physical` with `physical_spectrum=false` and synthetic fingerprints mapping; it validates only the protocol path and is never a physical spectrum.
- Phase 16C fingerprints/response validation are additive and backward-compatible with pre-16C `0.1.0`/`0.2.0` messages that do not carry `phase16c_v1` or fingerprint fields, except when a request activates `phase16c_v1`, a legacy response carries `eedf_protocol` with tabulated `eedf.available=true`, or responses claim fingerprinted v0.2 fields (then strict checks apply). Datasets that do not declare a `validity_domain` remain compatible only via explicit `validity_domain=null`, `domain_status="not_declared_by_spectral_dataset"` and a warning; the pipeline reports declared vs undeclared applicability-domain record counts, and declared model bounds are enforced strictly.
