# Phase 16C 验证报告：软件平台与合成基准范围（器件级物理验证 BLOCKED）

更新：2027-01-02。分支：`feat/phase16c-platform`。验证入口：

```bash
python scripts/run_phase16c_validation.py
python scripts/run_phase16c_standard_cases.py --backend contract_test
python -m pytest -q
python -m ruff check src tests scripts
python -m compileall -q src tests scripts
```

公开证据目录：`results/phase16c/`（报告 `phase16c_report.md`、摘要 `phase16c_validation_summary.json`、`tables/*.json`、`tables/evidence_hashes.csv`、`standard_cases/` 四标准算例产物）。真实受限交接/外部物理谱/缓存/日志仅存 gitignored `data_local/phase16c/`，公开文件只含派生指标、哈希与相对路径。

## 1. 闸门与检查汇总

| 检查 ID | 状态 | 证据表 |
|---|---|---|
| `P16C-WP1-UNIFIED-SEMANTICS-MIGRATION-01` | PASS | `results/phase16c/tables/wp1_unified_semantics_migration.json` |
| `P16C-WP2-EEDF-PROTOCOL-STRICT-01` | PASS | `results/phase16c/tables/wp2_eedf_protocol_strict.json` |
| `P16C-WP3-FINGERPRINT-CACHE-INVALIDATION-01` | PASS | `results/phase16c/tables/wp3_fingerprints_cache.json` |
| `P16C-WP4-PERIODICITY-STRICT-01` | PASS | `results/phase16c/tables/wp4_periodicity_strict.json` |
| `P16C-WP5-FOUR-STANDARD-CASES-01` | PASS | `results/phase16c/tables/wp5_four_standard_cases.json` |
| `P16C-WP6-WORKBENCH-CLI-END-TO-END-01` | PASS | `results/phase16c/tables/wp6_workbench_cli_end_to_end.json` |
| `P16C-WP5-LOCAL-ALINE-HANDOFF-01` | PASS_LOCAL_ONLY | `results/phase16c/tables/local_aline_handoff_spectral_evidence.json` |
| `P16C-WP7-PLATFORM-INSTALLABILITY-01` | PASS | `results/phase16c/tables/wp7_platform_installability.json` |
| `P16C-WP7-EVIDENCE-HYGIENE-01` | PASS | 公开证据无本机绝对路径/受限内容扫描 |

- Gate：**`PASS_FOR_SOFTWARE_PLATFORM_AND_SYNTHETIC_BENCHMARK_SCOPE_PHYSICAL_VALIDATION_BLOCKED`**
- 结果：9 项检查中 8 PASS + 1 `PASS_LOCAL_ONLY`，0 FAIL（`failed_check_ids=[]`）。
- Blocked：`DEVICE_LEVEL_PHYSICAL_VALIDATION_BLOCKED`、`ALINE_FULL_PERIOD_EXTERNAL_PHYSICAL_SPECTRUM_BLOCKED_OUT_OF_DECLARED_TE_DOMAIN`。
- 证据哈希：`results/phase16c/tables/evidence_hashes.csv`。

## 2. WP1 统一语义与迁移

`wp1_unified_semantics_migration.json` 全部为 `true`：

- `plasma_state_schema_version="0.2.0"`、`plasma_state_semantics_version="0.2.0-unified-effective-lumped-neutral-inclusive"`；统一 `Ar_total_neutral` 包含有效 `Ar*`，元素总量=中性（含有效池/能级子集）加电荷加权离子总量。
- `unified_ar_total_neutral_includes_effective_ar_star=true`；`level_resolved_cu_neutral_total_replaces_sum=true`（Cu 能级子集替代中性求和并校验 `Cu_total_neutral`/`metal_total_neutral`）。
- `legacy_v02_ground_only_ar_total_migrated=true`：旧 v0.2 仅基态 `Ar_total_neutral` 迁移并记录 provenance。
- `declared_unified_stale_totals_rejected=true`：已声明统一语义但总量陈旧/不一致时直接拒绝。
- `effective_ar_star_rejected_as_spectroscopic_level=true`；`phase16a_handoff_adapter_unified=true`；`phase16a_handoff_ar_star_level_rejected=true`。
- 当前统一语义 manifest 保存/加载不改写 provenance，加载前后 `request_content_sha256` 一致（见回归测试 `test_current_semantics_save_load_preserves_provenance_and_request_identity`），避免将带时间戳的迁移记录注入当前状态导致请求身份/缓存键漂移。

## 3. WP2 EEDF/双群电子协议

`wp2_eedf_protocol_strict.json`：

- `request_protocol_version="phase16c_v1"`；富状态请求 `representation="tabulated_eedf_plus_two_group_effective"`，真实支持标志与表示一致（`request_flags_ok=true`）。
- `forged_representation_rejected=true`：声明与支持标志/真实数据矛盾时拒绝。
- 策略拒绝：`auto_strict`、`require_tabulated_eedf`、`require_two_group_effective` 对不符合请求均明确拒绝（`consumer_policy_refusals` 全 `true`）。
- `acknowledged_approximation_recorded=true`：显式确认平均温度近似时记录处理方式；`scalar_only_auto_strict_ok=true`：仅标量平均温度且声明近似时 `auto_strict` 通过。
- `contract_test_pipeline_eedf_validation_ok=true`；`strict_response_extension_validation_ok=true`；`silent_ignore_rejected=true`；`bad_policy_mismatch_rejected=true`。
- 旧版/非协议请求与响应闭合：旧版请求 `eedf.available=true` 时拒绝 `auto_strict`（禁止静默单温折叠）、拒绝 `require_tabulated_eedf`/`require_two_group_effective`（消费端不真实读取表格 EEDF/双群）；`acknowledged_mean_temperature_approximation` 必须显式记录确认与近似告警；`spectral_consistency` 对旧版响应的 `eedf_protocol` 同样执行策略、确认与告警校验（回归测试覆盖）。

## 4. WP3 指纹与缓存失效

`wp3_fingerprints_cache.json`：

- `fingerprint_schema="pvdplasmatwin_content_fingerprints_v1"`；`package_code_fingerprint_ok=true`；`model_asset_content_change_detected=true`；`external_code_content_change_detected=true`；`canonical_config_fingerprint_ok=true`。
- 批量缓存：`batch_cache_hit_with_fingerprints=true`（第二次运行命中缓存且包含指纹）；`in_place_config_content_change_invalidates_cache=true`（原地修改配置内容后缓存键/指纹变化并重跑）。
- 缺失模型资产不再回退到资产根目录哈希：指定 `model_id` 时仅在 `asset_root` 内按相对路径解析，拒绝绝对路径/`..` 路径穿越；模型文件缺失时返回 `asset_kind="model_missing"`、`asset_present=false` 且不提供内容哈希；`asset_version` 不再用 `model_id` 冒充（回归测试覆盖）。
- 示例缓存键变化：`9ee973b008fe5d32821be2984f3629a96450146a70fea193d48759d02d7b5ceb` → `9dfb95d0c686e374c10cb133f91cd111e0c1e0767b4889b97a0380375c83b0f4`。

## 5. WP4 严格周期性

`wp4_periodicity_strict.json` 覆盖 7 种状态与流水线联动，全部按预期解析（`ok=true`）：

| 场景 | `complete_period` | `period_s` | 关键原因 |
|---|---|---|---|
| 缺失元数据瞬态 | `false` | `null` | `periodicity_metadata_missing` |
| 显式瞬态 | `false` | `null` | 元数据非周期 |
| 周期未收敛 | `false` | `null` | `metadata_periodic_converged_false` |
| 周期跨度错误 | `false` | `null` | `state_time_span_does_not_match_declared_period_s` |
| 元数据时间网格不匹配 | `false` | `null` | 网格不一致 |
| 合法完整周期 | `true` | `0.0002` | 无原因 |
| 周期子集 | `false` | `null` | `selected_time_indices_not_full_grid:2_of_3` |

流水线：`pipeline_missing_metadata_not_complete=true`、`pipeline_valid_complete_period_applicable=true`、`pipeline_subset_downgraded=true`。

严格元数据校验补充（回归测试 `test_periodicity_resolver_rejects_malformed_metadata_strictly` 覆盖）：`schema` 必须等于 `pvdplasmatwin_periodicity_metadata`（否则 `metadata_schema_invalid`），`schema_version` 必须受支持（否则 `metadata_schema_version_unsupported`）；`is_periodic` 必须为布尔 `true`；`periodic_converged` 缺失/非布尔/`false` 分别拒绝；`complete_period` 必须显式为 `true`；`period_s` 必须为非布尔有限正数；`time_grid_s` 为必需字段且必须为数值列表/数组并与状态 `time_s` 形状/有限性/数值一致；网格一致时还校验 `time_grid_start_s`/`time_grid_end_s`/`time_span_s` 必填且与状态一致；`n_periods_iterated` 非空时必须为非负整数（拒绝布尔/字符串/负数）。

## 6. WP5 四标准算例

`phase16c_standard_cases_summary.json` 与 `results/phase16c/standard_cases/`：

- 4/4 通过（`all_ok=true`，`n_passed=4`，`n_failed=0`；公开运行约 8.50 s），后端 `contract_test`（`physical_spectrum=false`，非物理谱）。
- 配置来源闭合：`run_standard_case` 重新计算当前工况/设备配置指纹并要求状态 `provenance["condition_config"]`/`provenance["device_config"]` 与当前配置匹配；自动状态缓存不匹配时记录 `stale_state_rerun=true`/`stale_state_reason` 并重跑后端；显式 `state_path` 来源不匹配直接拒绝（不静默复用旧谱/旧状态）；摘要新增 `expected_condition_config_fingerprint`、`device_config_file`、`device_config_sha256`、`expected_device_config_fingerprint`、`config_provenance_matches_current_configs`、`reused_existing_state`、`stale_state_rerun`、`stale_state_reason`（回归测试 `test_standard_case_revalidates_state_config_provenance` 覆盖）。
- 流水线校验摘要字段全部由逐记录校验结果派生（`request_identity_all_match`、`data_version_all_ok`、`applicability_domain_all_ok`、`constraint_vs_external_source_sink_distinguished`、`effective_ar_star_not_mapped_to_spectroscopic_level`、`metal_cr_included`、`background_ions_ledger_preserved`），不再硬编码为 `true`；并新增 `applicability_validity_domain_declared_records`/`..._not_declared_records` 统计（回归测试 `test_pipeline_validation_summary_flags_are_derived_from_records` 通过篡改单条记录验证摘要随之降级）。
- 三个稳态 DC 算例（`pure_ar_steady`、`ar_al_dcms_mode_b`、`ar_cu_dcms_mode_b`）：单时间点、无周期元数据；`complete_period=false`、`pulse_integrated.applicable=false`、`steady_time_averaged_available=true`；记录校验 1/1 通过，EEDF 协议记录 1，指纹校验记录 1，`effective_ar_star_not_mapped_to_spectroscopic_level=true`、`metal_cr_included=false`。
- `ar_al_hipims_trapezoid`：61×2=122 条记录全部校验通过（`n_failed=0`），`complete_period=true`、周期 `0.001 s`、区域权重 `{"IR":0.25,"bulk":0.75}`、梯形积分 `integration_method="trapezoidal"`、122 条记录/122 条 EEDF 协议记录/122 条指纹校验记录；区域转换计数 IR=4、bulk=4，空间加权 4 条；最高空间加权积分线为 `rad:contract:ArII:434p93`（ArII，434.929 nm，积分辐亮度 `1.0116e-5 J m^-2 sr^-1`，时间平均 `0.010116 W m^-2 sr^-1`）。

## 7. WP6 Workbench 与 CLI 端到端

`wp6_workbench_cli_end_to_end.json`：

- `cli_standard_cases_ok=true`；`cli_spectral_run_new_fields_ok=true`。
- Streamlit AppTest（`ui_ok=true`）：无异常/错误；六模块顺序 `设备与工况 / 物理求解 / 等离子体状态 / 工况空间 / 虚拟光谱 / 验证与数据`；状态元数据预览（schema 0.2.0/语义版本/周期性）与 JSON/NPZ/ZIP 下载按钮存在；Te/ne 演化图 `vega_lite_chart=2` 与演化选择框存在；失败批量任务重试按钮可用，修复规范后重试成功且失败数为 0，重跑后按钮禁用；外部 EEDF 策略选项包含 `auto_strict`、`acknowledged_mean_temperature_approximation`、`require_tabulated_eedf`、`require_two_group_effective`；`contract_test` 光谱结果含 EEDF 协议/指纹/周期性/脉冲不适用/稳态平均可用，并存在请求 JSON、pipeline JSON、四个 CSV 与 ZIP 下载。
- 运行耗时约 5.09 s（AppTest 局部运行）。

## 8. 本地真实 A 线交接证据（LOCAL_ONLY）

`local_aline_handoff_spectral_evidence.json`、本地产物 `data_local/phase16c/aline_handoff_in_domain/` 与 `aline_handoff_out_of_domain/`（不入公开仓库）：

- 源交接：Phase 16A `phase16a-wp1-integrated-al-anchor`，schema `pvdplasmatwin_phase16a_periodic_state_handoff 0.1.0`，31 个时间点/双区 IR+bulk，交接 SHA256 `50ada8cf1c26a8820202d4ddf064160db0fbf22b1bd451a90be3b7357fe98716`（公开表仅记录哈希）。
- 统一 v0.2 适配后选择域内子集 `time_indices=[1,2]`、两区共 4 条记录，经只读外部 ArSpecTwin 消费端（`external_consumer`）产生真实物理谱（`physical_spectrum=true`）：4 条记录全部校验通过，`eedf_protocol_records=4`、`fingerprints_verified_records=4`，最大准中性相对误差 `1.175e-15`，最大约束相对误差 `1.316e-13`。
- 最高空间加权谱线：`rad:ArI:T07->ArI:T02`（ArI，811.754 nm），积分辐亮度 `2.384e-5 J m^-2 sr^-1`，时间平均 `0.7152 W m^-2 sr^-1`；本地运行约 71 s。
- 周期性严格降级：`complete_period=false`、原因 `selected_time_indices_not_full_grid:2_of_31`，`pulse_integration_applicable=false`，不把域内子集当完整周期/脉冲积分。
- 完整周期（31 点）因余辉最低 Te 约 `0.091 eV`（状态 Te 范围 `0.091186–2.330327 eV`）低于外部模型声明连续域 `[1.0, 4.5] eV`，被外部消费端显式拒绝；`full_period_external_physical_spectrum_status="BLOCKED_OUT_OF_DECLARED_TE_DOMAIN"`，`out_of_domain_rejection_evidence=true`。
- 边界：`state_modified=false`、`arspec_repository_modified=false`；仅为模型假设/协议范围证据，非完整周期、非器件/实验验证。

## 9. WP7 平台/可安装性与测试

- `wp7_platform_installability.json`：`platform_ok=true`；`info` 返回 `version=0.2.0`、`plasma_state_schema=0.2.0`、`phase16c_models` 六项与 `phase16c_status`、`arspec_dependency="none (independent development; versioned file adapter only)"`。
- 公开标准算例配置随包打包（`pvdplasmatwin.data.standard_cases`，wheel 内 6 个 JSON 文件），与 `examples/configs/` 字节级同步测试通过；wheel 隔离安装后 CLI `info` 与 `standard-cases` smoke 由 CI 验证。
- 证据卫生：公开证据不含本机绝对路径（`absolute_path_hits=[]`）；受限/本地谱与缓存仅在 `data_local/phase16c/`。
- 实际交付前检查（2027-01-02，`PYTHONPATH=src` 指向本 worktree，使用项目 `.venv` Python 3.13）：
  - `python -m pytest -o addopts="" -q --disable-warnings`：`340 passed, 8 skipped, 8 warnings in 168.74s`，退出码 0；回归覆盖当前统一语义状态保存/加载不改写 provenance、加载前后请求内容哈希一致、严格周期性元数据畸形输入、缺失模型资产指纹、标准算例配置来源校验/陈旧状态重跑/显式拒绝、流水线摘要逐记录派生、旧版 EEDF 协议拒绝与一致性校验。
  - `python -m ruff check src tests scripts`：全部通过；`python -m compileall -q src tests scripts`：通过。
  - `python scripts/run_phase16c_validation.py`：退出码 0，gate `PASS_FOR_SOFTWARE_PLATFORM_AND_SYNTHETIC_BENCHMARK_SCOPE_PHYSICAL_VALIDATION_BLOCKED`，9 项检查 8 PASS + 1 `PASS_LOCAL_ONLY`、0 FAIL，`failed=[]`。
  - Phase 16B 兼容回归 `python scripts/run_phase16b_validation.py`：退出码 0，gate `PASS_FOR_SOFTWARE_AND_PROTOCOL_SCOPE_DEVICE_VALIDATION_BLOCKED`，`failed=[]`；`P16B-WP4-MULTI-TIME-DUAL-ZONE-PIPELINE-01` 在显式一致周期性元数据 fixture 下通过，`P16B-WP6-CLI-WORKBENCH-CONSISTENCY-01` 的 CLI/直接请求哈希一致（`a00b58a00b5dce0343a4b742f055493430a1a03542c3517616146237d2bed392`），UI/CLI 身份一致；本地真实周期 artifact 缺失时如实 `NOT_EVALUATED_LOCAL_ARTIFACT_ABSENT`。
  - wheel 构建（隔离构建环境执行 `pip wheel . --no-deps`，产出 `pvdplasmatwin-0.2.0-py3-none-any.whl`，含 6 个 `data/standard_cases/*.json`）并在临时 `--target` 目录安装，确认导入路径来自 wheel 安装目录而非源码树：`pvdplasmatwin info` 显示版本 0.2.0/schema 0.2.0/`phase16c_models`/`phase16c_status`；`standard-cases --case-id pure_ar_steady --backend contract_test --no-transitions` 通过（`all_ok=true`）；`validate-state` 通过；完全隔离的新 venv 安装 smoke 由 CI 执行。

## 10. 局限与未闭合项

- 公开标准算例与 `contract_test` 谱不是物理光谱；真实物理谱仅本地只读外部消费域内子集，完整周期因外部声明 Te 域阻塞。
- 适用域兼容说明：外部光谱数据集未声明 `validity_domain` 时，协议保留 `validity_domain=null` + `domain_status="not_declared_by_spectral_dataset"` + 显式告警以兼容既有 Phase 16B 契约 fixture；流水线摘要分别统计已声明/未声明记录数（`applicability_domain_all_ok` 仍要求字段合法且告警显式）。真实外部 ArSpecTwin 模型在声明温度边界时必须严格按声明边界校验并拒绝域外输入。
- 不构建金属 CR/Al/Cu 谱线；混合背景仅保留真实 `ne` 与完整离子电荷账本；有效 `Ar*` 永不映射真实能级。
- 不修改 A 线物理方程/速率/阈值，不声称解决 A 线物理开放项；严格 published-fit 全周期、多物种固定态、evaluated 数据等仍开放。
- 器件级/实验物理验证保持 BLOCKED。
