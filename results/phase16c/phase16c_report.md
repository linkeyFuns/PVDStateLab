# Phase 16C Validation Report

- Gate status: `PASS_FOR_SOFTWARE_PLATFORM_AND_SYNTHETIC_BENCHMARK_SCOPE_PHYSICAL_VALIDATION_BLOCKED`
- Core checks passed: `True`
- Failed checks: `[]`
- Blocked items: `['DEVICE_LEVEL_PHYSICAL_VALIDATION_BLOCKED', 'ALINE_FULL_PERIOD_EXTERNAL_PHYSICAL_SPECTRUM_BLOCKED_OUT_OF_DECLARED_TE_DOMAIN']`

## Headline

- `plasma_state_schema_version`: `"0.2.0"`
- `plasma_state_semantics_version`: `"0.2.0-unified-effective-lumped-neutral-inclusive"`
- `periodicity_metadata_schema`: `"pvdplasmatwin_periodicity_metadata"`
- `fingerprint_schema`: `"pvdplasmatwin_content_fingerprints_v1"`
- `unified_contract_and_migration`: `true`
- `eedf_protocol_strict`: `true`
- `fingerprints_and_cache_invalidation`: `true`
- `periodicity_strict`: `true`
- `standard_cases_public_passed`: `"4/4"`
- `standard_cases_backend`: `"contract_test"`
- `standard_cases_physical_spectrum`: `false`
- `hipims_complete_period`: `true`
- `workbench_cli_end_to_end`: `true`
- `local_real_aline_handoff_evidence`: `true`
- `local_real_aline_full_period_spectrum_status`: `"BLOCKED_OUT_OF_DECLARED_TE_DOMAIN"`
- `physical_validation_status`: `"BLOCKED_DEVICE_LEVEL_VALIDATION"`
- `arspec_repository_modified`: `false`

## Checks

- `P16C-WP1-UNIFIED-SEMANTICS-MIGRATION-01` [PASS]: WP1: unified PlasmaState v0.2 semantics, legacy migration, Cu level totals and Phase 16A handoff adapter
- `P16C-WP2-EEDF-PROTOCOL-STRICT-01` [PASS]: WP2: EEDF/two-group protocol with explicit support flags and strict consumer acknowledgment policies
- `P16C-WP3-FINGERPRINT-CACHE-INVALIDATION-01` [PASS]: WP3: content/code/config fingerprints and batch cache invalidation on in-place config content change
- `P16C-WP4-PERIODICITY-STRICT-01` [PASS]: WP4: strict explicit periodicity metadata resolver; transients/subsets never labeled complete periods
- `P16C-WP5-FOUR-STANDARD-CASES-01` [PASS]: WP5: four standard cases (pure Ar, Ar-Al DCMS, Ar-Cu DCMS, Ar-Al HiPIMS) with time/zone/pulse integration
- `P16C-WP6-WORKBENCH-CLI-END-TO-END-01` [PASS]: WP6: six-module Workbench enhancements (export bundle, diagnostics, failed-task retry, EEDF policy UI) and CLI standard/spectral commands
- `P16C-WP5-LOCAL-ALINE-HANDOFF-01` [PASS_LOCAL_ONLY]: WP5: local-only real Phase 16A handoff -> unified adapter -> external ArSpecTwin in-domain physical spectral evidence
- `P16C-WP7-PLATFORM-INSTALLABILITY-01` [PASS]: WP7: CLI info metadata, package entrypoint/dependencies and reproducible public standard-case evidence
- `P16C-WP7-EVIDENCE-HYGIENE-01` [PASS]: WP7: generated Phase 16C public evidence contains no local absolute paths

## Bounded claim

Phase 16C delivers a unified PlasmaState v0.2 semantics contract with legacy migration and a Phase 16A handoff adapter, a strict EEDF/two-group protocol that distinguishes real support from acknowledged mean-temperature approximation, content/code/config fingerprints for cache invalidation, strict explicit periodicity resolution, time/zone/pulse-integrated spectral pipeline on four standard cases, enhanced six-module Workbench task recovery/diagnostics/export, and CLI/packaging/smoke closure. Public standard-case spectra use the synthetically labelled contract_test backend and are not physical spectra. Real physical spectra require the local read-only external ArSpecTwin consumer; only an explicitly selected in-domain subset of the real Phase 16A handoff was run locally and is not a complete period or pulse integral. The full period is blocked because afterglow electron temperatures fall below the declared external model domain. No metal CR, no ArSpecTwin repository modification and no Ar* mapping to real spectroscopic levels were introduced. Device-level physical validation remains BLOCKED.

## Local-only artifacts

- `data_local/phase16c/` (real restricted-derived states, full pipeline outputs and logs)
