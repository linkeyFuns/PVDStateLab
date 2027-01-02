# Phase 16C：统一语义、EEDF 消费协议、内容指纹、严格周期性与四标准算例平台

更新：2027-01-02。分支：`feat/phase16c-platform`；基线：Phase 16B PR #11 最新分支 `e387633`。范围：WP1 统一 PlasmaState v0.2 语义与 Phase 16A 交接适配、WP2 EEDF/双群电子消费协议、WP3 内容/代码/配置指纹与缓存失效、WP4 严格周期性元数据、WP5 四标准算例时间/区域/脉冲积分光谱流水线、WP6 六模块 Workbench/任务恢复/诊断/导出增强、WP7 CI/可安装性/CLI/快速开始与端到端回归。**不修改 A 线放电物理方程、速率或阈值；不等待 A 线完成；不伪造数据/速率/收敛/物理谱；不构建金属 CR；不修改 ArSpecTwin 仓库或引入运行期依赖；不修改 `legacy/`；器件级物理验证保持 BLOCKED。**

## 1. WP1 统一 PlasmaState v0.2 语义与迁移

实现：`src/pvdplasmatwin/state/plasma_state.py`、`state/io.py`、`export.py`、`interop.py`；契约见 [plasma_state_contract.md](plasma_state_contract.md)、决策见 [ADR-0019](decisions/ADR-0019-phase16c-unified-plasma-state-eedf-fingerprints-periodicity.md)。

- `SCHEMA_VERSION` 保持 `0.2.0`（字段/单位/形状/序列化兼容），新增语义版本 `PLASMA_STATE_SEMANTICS_VERSION="0.2.0-unified-effective-lumped-neutral-inclusive"`，写入 manifest 顶层 `plasma_state_semantics_version` 与 `species_totals_semantics`；消费端在 provenance 未显式记录时按当前统一语义版本解释，旧语义迁移/Phase 16A 适配在 provenance 中记录来源与策略。
- 统一总量语义（`species_totals_m3` 存在时逐时/逐区校验，容差 `1e-6`）：

$$n_{\mathrm{neutral}}(E)=\sum_{s\in E,\ z_s=0} n_s\quad(\text{包含有效集总 } \mathtt{Ar^*}),\qquad
n_{\mathrm{ion}}(E)=\sum_{s\in E,\ z_s>0} z_s n_s,$$

$$n(E)=n_{\mathrm{neutral}}(E)+n_{\mathrm{ion}}(E).$$

  - 若存在元素 $E$ 的已分辨中性能级子集 `level_populations_m3[E]`（当前为 Cu），中性总量由该子集能级布居之和替代中性物种求和：$n_{\mathrm{neutral}}(E)=\sum_{\ell\in E} n_{E,\ell}$（Cu 导出约定 `species_densities_m3["Cu"]` 为基态，子集包含基态与激发态，不重复叠加）。
  - `metal_total_neutral`/`metal_total_ion` 为 Al/Cu 对应总量之和；`species_totals_m3` 仅允许规范物种 ID 与已声明总量键（`Ar_total_neutral/ion/total`、`Al_*`、`Cu_*`、`metal_total_neutral/ion`），禁止任意未知聚合键。
  - 旧 v0.1 加载按 Phase 16B 加法迁移；未声明统一语义的旧 v0.2 manifest 检测到旧式“仅基态 Ar”的 `Ar_total_neutral` 时重算统一总量并在 `provenance["plasma_state_semantics"]`/`schema_migrations` 记录；**已声明统一语义但总量陈旧/不一致的 manifest 直接拒绝**，不静默改写；已声明当前统一语义版本的 manifest 加载不改写 provenance，确保保存/加载状态生成相同请求哈希。
- Phase 16A 交接适配：`validate_phase16a_handoff` / `load_phase16a_handoff` / `phase16a_handoff_to_plasma_state` 只读校验 `pvdplasmatwin_phase16a_periodic_state_handoff 0.1.0`（含指纹哈希、双区/时间网格、有效 `Ar*` 守卫），转换到统一 v0.2 语义并写入显式周期性元数据；不导入 A 线代码。A 线交接的旧 `Ar_total_neutral`（仅基态 Ar）被显式迁移为包含有效 `Ar*` 的统一总量，并在 provenance 中保留源语义版本与迁移策略。
- 有效 `Ar*` 仍只作为 `effective_lumped` 中性池，禁止出现在 `level_populations_m3` 或任何 `Ar*` 前缀的光谱能级 ID；测试覆盖 `Ar*` 作为能级被拒绝、Cu 能级子集总量替代、错配总量拒绝与 Phase 16A 适配。

## 2. WP2 EEDF、双群电子与 Maxwellian 近似消费协议

实现：`src/pvdplasmatwin/interop.py`、`scripts/arspec_fixed_charge_state_consumer.py`、`src/pvdplasmatwin/spectral_consistency.py`、`spectral_pipeline.py`。

请求在既有 v0.2 字段上新增 `eedf` 协议段，记录级同步回显：

| 字段 | 取值/说明 |
|---|---|
| `protocol_version` | `"phase16c_v1"` |
| `representation` | `scalar_mean_temperature_only`、`tabulated_eedf`、`two_group_effective`、`tabulated_eedf_plus_two_group_effective` |
| `tabulated_eedf_available` / `tabulated_eedf_real_support` | 是否存在并真实消费表格 EEDF（`eedf` 对象存在且带能量/概率表） |
| `electron_groups_available` / `electron_groups_real_support` | 是否存在并真实消费双群电子数据 |
| `electron_groups_model` | 如 `two_group_effective`，有效双群密度/温度/能量闭合在状态构造时已校验 |
| `scalar_mean_temperature_available` | 是否仅有 `electron_temperature_eV` 平均温度近似 |
| `mean_temperature_approximation_is_real_eedf_support` | 恒为 `false`：平均温度不是真实 EEDF 分布支持 |
| `real_support_distinction` | 机器可读说明文本 |
| `handling.mean_temperature_approx_requires_explicit_policy` | `true`，消费策略必须显式 |

- 表示必须与支持标志及实际数据一致（例如有表格 EEDF 与双群时只能声明 `tabulated_eedf_plus_two_group_effective`）；伪造/矛盾表示直接拒绝，不静默接受。
- 消费者策略（CLI `--eedf-policy`、Workbench 下拉、流水线选项 `eedf_policy`，默认 `auto_strict`）：
  - `auto_strict`：仅有平均温度时允许并标注近似；存在表格 EEDF 或电子群（真实分布支持）时要求响应明确记录消费方式，禁止静默忽略电子群，否则拒绝；
  - `acknowledged_mean_temperature_approximation`：显式确认使用平均温度近似替代分布支持，并在响应记录中保留该确认；
  - `require_tabulated_eedf`：要求请求真实携带表格 EEDF，否则拒绝；
  - `require_two_group_effective`：要求真实双群电子数据，否则拒绝。
- 响应扩展校验：`eedf_protocol` 回显协议版本、表示、策略与处理方式（`mean_temperature_approximation_acknowledged`/真实支持消费标记），与请求不匹配或策略未记录即拒绝；`contract_test` 后端显式使用非物理测试策略 `contract_test_synthetic_not_physical` 并标注 `physical_spectrum=false`。
- 旧版/非协议请求与响应同样受约束：旧版请求 `eedf.available=true` 时消费端拒绝 `auto_strict`（禁止静默平均温度折叠），拒绝 `require_tabulated_eedf`/`require_two_group_effective`（消费端不真实读取表格 EEDF/双群），仅显式 `acknowledged_mean_temperature_approximation` 可继续并记录确认与近似告警；`spectral_consistency` 对旧版响应的 `eedf_protocol` 也执行策略白名单、确认与告警校验。
- 边界：不新增金属 CR，不修改 ArSpecTwin；平均温度外推的物理局限显式记录，不把协议测试谱或外部模型假设结果当实验验证。

## 3. WP3 内容/代码/配置指纹与缓存失效

实现：`src/pvdplasmatwin/fingerprints.py`、`spectral_pipeline.py`、`scripts/arspec_fixed_charge_state_consumer.py`、`batch.py`。指纹 schema：`pvdplasmatwin_content_fingerprints_v1`。

| 指纹 | 内容 |
|---|---|
| `package_code_fingerprint` | 包版本与全部 `.py` 源码内容哈希（文件数） |
| `model_asset_fingerprint` | 外部模型资产（文件或目录树）的实际内容 SHA256、文件数、字节数与可用版本元数据 |
| `arspectwin_code_fingerprint` | 外部 ArSpecTwin 源码只读内容哈希、`pyproject.toml` 版本与哈希、Python 文件数（不导入外部仓库） |
| `config_fingerprint` | 规范化 JSON（排序键、紧凑分隔、`allow_nan=False`）SHA256 |
| 消费者/请求/数据集相关哈希 | 消费脚本内容哈希、请求内容哈希、数据集内容哈希与外部响应回显校验 |

- 流水线在每条响应校验中要求指纹存在、schema 正确且与本地计算的脚本/模型资产/外部代码/配置指纹一致；不一致即拒绝，防止旧谱或用错模型/代码的结果被复用。
- 缺失模型资产严格处理：指定 `model_id` 时只在 `asset_root` 内按相对路径解析，拒绝绝对路径、空路径段与 `..` 穿越；模型文件缺失时返回 `asset_kind="model_missing"`、`asset_present=false` 且不产生内容哈希，不回退为资产根目录哈希，也不把 `model_id` 冒充为 `asset_version`。
- 外部消费缓存键包含请求内容哈希、消费脚本哈希、后端配置与模型/外部代码/资产/配置指纹；缓存命中前核对指纹，内容变化即重跑。
- 批量任务缓存键纳入配置文件内容哈希（原地修改内容也失效）、状态内容、相关选项、模型资产与代码/配置指纹；缓存条目记录指纹并在命中前校验产物完整性。缓存版本 `BATCH_CACHE_VERSION="0.2.0"`。

## 4. WP4 严格周期性元数据

实现：`src/pvdplasmatwin/periodicity.py`、`export.py`、`state/plasma_state.py`、`spectral_pipeline.py`。元数据 schema：`pvdplasmatwin_periodicity_metadata 0.1.0`，存放于 `provenance["periodicity"]`（兼容读取 `applicability["periodicity"]`）。

| 字段 | 说明 |
|---|---|
| `is_periodic` | 显式声明是否周期状态（必须为布尔 `true`） |
| `complete_period` | 导出方候选声明（必须为布尔 `true`，仍由消费端严格复核） |
| `period_s` | 周期长度 [s]，周期态要求有限正数且与状态时间网格跨度一致（相对容差 `1e-6`） |
| `time_grid_s` | 必需字段：状态完整时间网格，必须为数值列表/数组并与状态 `time_s` 形状、有限性、数值一致 |
| `time_grid_start_s` / `time_grid_end_s` / `time_span_s` | 网格一致时必需，必须与状态网格起止/跨度一致 |
| `periodic_converged` / `n_periods_iterated` | 周期收敛声明（缺失/非布尔/`false` 均拒绝）；迭代周期数（非空时必须为非负整数） |
| `source` / `warnings` | 元数据来源与告警 |

`resolve_state_periodicity(state, selected_time_indices)` 仅在元数据显式且一致、时间跨度等于声明周期且选中全部时间索引时返回 `complete_period=true`、`period_s=声明值`；否则返回 `complete_period=false`、`period_s=null` 并列出原因，包括：

- `periodicity_metadata_missing`（普通瞬态或未声明元数据永不推断为完整周期）；
- `metadata_schema_invalid`、`metadata_schema_version_unsupported`、`metadata_is_periodic_not_true`、`metadata_periodic_converged_missing`/`_not_boolean`/`_false`、`metadata_complete_period_not_true`/`_false`；
- `metadata_period_s_missing`/`metadata_period_s_not_numeric`/`metadata_period_s_invalid`；
- `metadata_time_grid_missing`、`metadata_time_grid_shape_or_finiteness_mismatch`、`metadata_time_grid_values_mismatch_state`、`metadata_time_grid_start_s_missing`/`_not_numeric`/`_mismatch`、`metadata_time_grid_end_s_*`、`metadata_time_span_s_*`；
- `metadata_n_periods_iterated_invalid`；
- `state_time_span_not_positive`、`state_time_span_does_not_match_declared_period_s`；
- `selected_time_indices_not_full_grid:k_of_n`、`selected_time_index_out_of_range`。

流水线将解析结果写入 `periodicity`：`complete_period`、`period_s`、`reasons`、`warnings`、`metadata_source`、`is_periodic_declared`、`periodic_converged`、`time_grid_matches_state`、`selection_covers_all_times`、`metadata_schema` 等。仅 `complete_period=true` 时脉冲积分 `pulse_integrated.applicable=true`；稳态单时间状态给出 `integration_method="not_applicable_steady_state"`、`steady_time_averaged_available=true`（时间平均即该时刻值），不谎称为脉冲积分；周期子集/普通瞬态 `pulse_integrated.applicable=false`，积分仅作为部分区间积分并显式标注。

## 5. WP5 四标准算例与时间/区域/脉冲光谱流水线

实现：`src/pvdplasmatwin/standard_cases.py`；CLI `standard-cases`、`spectral-aline-handoff`；脚本 `scripts/run_phase16c_standard_cases.py`。

四个标准算例（均走真实放电后端 `run_condition_config`，配置 JSON 打包在 `src/pvdplasmatwin/data/standard_cases/` 并与 `examples/configs/` 同步测试）：

| case_id | 放电类型 | 配置 | 区域权重 | 完整周期/脉冲积分 |
|---|---|---|---|---|
| `pure_ar_steady` | 稳态 DC | `condition_pure_ar_steady_v0.1.json` | `chamber: 1.0` | `false` / 不适用（稳态时间平均可用） |
| `ar_al_dcms_mode_b` | 稳态 DC（模式 B） | `condition_ar_al_dcms_mode_b_v0.1.json` | `chamber: 1.0` | `false` / 不适用 |
| `ar_cu_dcms_mode_b` | 稳态 DC（模式 B） | `condition_ar_cu_dcms_mode_b_v0.1.json` | `chamber: 1.0` | `false` / 不适用 |
| `ar_al_hipims_trapezoid` | 周期脉冲 HiPIMS | `condition_ar_al_hipims_trapezoid_v0.1.json` | `IR: 0.25, bulk: 0.75` | `true` / 梯形积分，周期 `0.001 s`，61×2=122 条记录 |

输出目录包含：`state/plasma_state.json`（及 NPZ）、`spectra/arspec_request.json`、`spectra/pipeline_result.json`、逐记录 `spectra/records/record_*.json`、`time_resolved_spectra.csv`、`spatial_weighted_time_resolved_spectra.csv`、`pulse_integrated_spectra.csv`、`spatial_weighted_pulse_integrated_spectra.csv`；`summary` 汇总每算例校验指标、周期性检查、周期/区域/脉冲聚合与 CSV 路径。公开标准算例默认 `backend="contract_test"`（`physical_spectrum=false`，非物理协议测试）；可切换 `external_consumer` 只读外部物理消费，但需显式提供外部环境与适用域内状态。

配置来源闭合：标准算例重新计算当前工况/设备配置指纹并要求状态 `provenance["condition_config"]`/`provenance["device_config"]` 与当前配置匹配；自动状态缓存不匹配时标记 `stale_state_rerun=true`/`stale_state_reason` 并重跑 backend；显式 `state_path` 不匹配直接拒绝（不静默复用陈旧状态/旧谱）。流水线校验摘要字段（身份/数据版本/适用域/约束与外部源汇区分/`Ar*` 不映射/金属 CR/背景离子账本）全部由逐记录校验结果派生，并统计适用域已声明/未声明记录数。

空间加权与时间积分沿用 Phase 16B 定义（归一化区域权重 $w_z>0,\sum_z w_z=1$）：

$$L_\ell^{\mathrm{spatial}}(t_i)=\sum_z w_z L_{\ell,z}(t_i),\qquad
E_{\ell,z}=\int_{t_0}^{t_{N-1}} L_{\ell,z}(t)\,dt\ \text{（梯形积分，仅完整周期可用于脉冲积分）},$$

$$\bar L_{\ell,z}=E_{\ell,z}/(t_{N-1}-t_0).$$

A 线交接：`spectral-aline-handoff --handoff <json> --output-dir <dir> [--backend external_consumer] [--save-state]` 读取 Phase 16A 周期交接，经统一 v0.2 适配后调用同一流水线；可用 `--time-indices`/`--zone-ids` 选择域内子集，`--save-state` 保存统一 v0.2 状态供后续模块复用。完整周期若存在域外样本，外部消费端必须显式拒绝，不静默裁剪。

## 6. WP6 六模块 Workbench、任务恢复、诊断与导出

实现：`src/pvdplasmatwin/app/unified_workbench.py`、`cli.py`。详见 [workbench.md](workbench.md)。

- 六模块顺序保持：`设备与工况 / 物理求解 / 等离子体状态 / 工况空间 / 虚拟光谱 / 验证与数据`，全部调用真实后端。
- 等离子体状态导出增强：展示元数据预览（schema/语义版本/周期性/总量/警告）、PlasmaState JSON/NPZ/ZIP 打包下载；状态演化页新增 Te/ne 诊断图（真实状态数据，`st.line_chart`）与演化选择。
- 工况空间：批量任务失败后可点击“重试失败任务”（`btn_unified_batch_retry_failed`），修复规范后重试恢复，全部成功后按钮禁用；状态/缓存/错误显式显示。
- 虚拟光谱：新增外部消费 EEDF 策略选择（`auto_strict` / `acknowledged_mean_temperature_approximation` / `require_tabulated_eedf` / `require_two_group_effective`）、温度策略/波长范围/LOS/容差参数、周期性/脉冲适用性显示、前 3 条诊断谱线图、完整 JSON/CSV/ZIP 下载。
- 验证与数据：新增 Phase 16C 验证摘要（gate/checks/failed/blocked/headline，读取 `results/phase16c/phase16c_validation_summary.json`）。
- CLI 同步：`info` 增加 `phase16c_models`/`phase16c_status`；`spectral-run` 新增 `--eedf-policy`、`--temperature-policy`、`--min-nm`、`--max-nm`、`--los-m`、`--target-tolerance`；新增 `standard-cases` 与 `spectral-aline-handoff` 命令。

## 7. WP7 CI、可安装性、CLI 与快速开始

- 打包：`pyproject.toml` 的 `pvdplasmatwin.data` 包数据加入 `standard_cases/*.json`，标准算例配置随 wheel 安装，`pvdplasmatwin standard-cases` 在隔离安装环境无需源码树即可运行；独立消费脚本仍作为仓库文件/显式 `--consumer-script` 路径由 ArSpecTwin venv 只读执行。
- CI（`.github/workflows/ci.yml`）：运行 Phase 16B 与 Phase 16C 验证脚本、新增 `standard-cases` CLI smoke、独立 wheel 构建并安装到干净环境后执行 `pvdplasmatwin info` 与 `pvdplasmatwin standard-cases --case-id pure_ar_steady --backend contract_test` 端到端 smoke。
- 快速开始见 [quickstart.md](quickstart.md)；验证证据见 [validation_phase16c.md](validation_phase16c.md)。

## 8. 边界与阻塞

- 公开标准算例与 `contract_test` 谱为显式合成协议测试（`physical_spectrum=false`），**不是**物理/实验光谱；外部 `external_consumer` 谱为本地只读 ArSpecTwin 模型假设结果，非器件/实验验证。
- 本地真实 A 线交接仅完成域内子集（`time_indices=[1,2]`，IR/bulk，共 4 条记录）的真实物理谱校验；因状态余辉最低 Te 约 `0.091 eV` 低于外部模型声明连续域 `[1.0, 4.5] eV`，完整 31 点周期被显式拒绝（`BLOCKED_OUT_OF_DECLARED_TE_DOMAIN`），不能给出完整周期/脉冲积分真实谱。
- 金属 CR/Al/Cu 谱线、有效 `Ar*` 映射真实能级、多物种固定态、evaluated 数据等缺口保持原状；不修改 ArSpecTwin；真实受限状态/完整谱/缓存仅存 gitignored `data_local/phase16c/`，公开仓库只保留派生指标/哈希/相对路径，无本机绝对路径。
- 适用域兼容说明：外部光谱数据集未声明 `validity_domain` 时保留 `validity_domain=null` + `domain_status="not_declared_by_spectral_dataset"` + 显式告警以兼容既有契约 fixture，流水线摘要显式统计已声明/未声明记录数；真实外部模型声明温度/密度边界时严格按边界拒绝域外输入。
- 器件级物理验证保持 BLOCKED；无下一阶段自动启动，需要用户另行确认。
