# ADR-0019: Phase 16C 统一 PlasmaState v0.2 语义、EEDF 消费协议、内容指纹与严格周期性

- 状态：已接受（Phase 16C，2027-01-02）
- 相关：`docs/plasma_state_contract.md`、`docs/phase16c_platform.md`、ADR-0018、`docs/interop/arspec_fixed_charge_state_spectrum_v0.2.md`

## 背景

Phase 16B 已把 `PlasmaState` 升级到 v0.2 加法契约（动态气体、双群电子、物种总量、已分辨能级子集）并引入固定电荷态光谱 v0.2 协议，但在软件平台化过程中出现四类问题：

1. A 线与 B 线对 `Ar_total_neutral`、`Ar*` 及金属中性总量的语义不一致：A 线 Phase 16A 交接数据的 `Ar_total_neutral` 只闭合到基态 Ar（不含有效集总 `Ar*`），B 线旧 v0.2 导出/适配也未统一校验总量；同一 schema 版本存在语义漂移风险。
2. 光谱请求对 Maxwellian 平均温度近似、双群电子与显式 EEDF 表格的支持缺少机器可读的 real-support 区分，外部消费者可能静默忽略电子群或把平均温度当真实 EEDF 支持。
3. 批量缓存与外部消费缓存未包含实际数据内容哈希、模型资产版本、代码版本和配置指纹，存在旧谱/旧缓存被复用的风险。
4. 流水线用“时间跨度 > 0”或调用方声明判断 `complete_period`，普通瞬态或周期子集可能被错误标为完整周期；同时缺少对应四个标准算例的公开、可复跑端到端流水线。

## 决策

1. **统一 v0.2 语义版本**：保留 `SCHEMA_VERSION="0.2.0"` 与既有字段/单位/形状不变，新增 `PLASMA_STATE_SEMANTICS_VERSION="0.2.0-unified-effective-lumped-neutral-inclusive"`，并在 manifest 元数据与导出 provenance 中声明 `species_totals_semantics`：
   - `<El>_total_neutral` 为该元素全部中性物种之和，**包含有效集总 `Ar*`**；当存在已分辨中性能级子集（当前为 Cu `level_populations_m3`）时，能级布居之和替代该元素的中性物种求和；
   - `<El>_total_ion` 为全部离子的电荷加权和 $\sum_i z_i n_i$；`<El>_total = neutral + ion`；`metal_total_neutral`/`metal_total_ion` 为非 Ar 元素（Al/Cu）对应总量之和；
   - `species_totals_m3` 只允许规范物种 ID 与已声明总量键；存在时按上述定义逐区/逐时校验（相对容差 `1e-6`），拒绝陈旧/不一致总量，避免同一 schema 版本下的语义漂移；
   - 有效 `Ar*` 仍是 `effective_lumped=true` 中性池，绝不进入 `level_populations_m3`，也不映射为任何真实光谱能级。
2. **旧语义迁移**：加载旧 v0.1 manifest 时沿用加法迁移；加载未声明统一语义的旧 v0.2 manifest 时检测旧式“仅基态 Ar”的 `Ar_total_neutral`，按统一语义重算总量并在 `provenance["plasma_state_semantics"]` 与 `schema_migrations` 记录迁移来源/策略/差异；已声明统一语义但总量不一致的 manifest 直接拒绝而非静默改写；已声明当前统一语义版本的 manifest 加载时不改写 provenance（避免注入带时间戳的迁移记录），保证保存/加载前后请求身份与缓存键确定一致。Phase 16A 周期状态交接文件由 `phase16a_handoff_to_plasma_state` 只读适配为统一 v0.2 状态（不导入 A 线代码），保留原交接指纹并声明 `from_semantics_version`/`to_semantics_version`。
3. **EEDF/电子群消费协议 `phase16c_v1`**：v0.2 光谱请求新增机器可读 `eedf` 协议段与记录级电子群/支持标志：
   - `protocol_version="phase16c_v1"`；
   - `representation` 取 `scalar_mean_temperature_only`、`tabulated_eedf`、`two_group_effective`、`tabulated_eedf_plus_two_group_effective` 之一，且必须与 `tabulated_eedf_real_support`/`electron_groups_real_support` 及实际数据一致；伪造表示直接拒绝；
   - 明确区分“真实分布支持”（表格 EEDF 或双群数据）与 Maxwellian 平均温度近似；已有 `electron_groups` 或表格 EEDF 的唯一电子群状态不得静默忽略电子群。
   - 消费者策略：`auto_strict`（默认；存在真实支持/电子群时要求响应显式记录处理方式，禁止静默忽略，纯标量平均温度近似允许并标注）、`acknowledged_mean_temperature_approximation`（显式确认平均温度近似）、`require_tabulated_eedf`、`require_two_group_effective`；策略不满足时拒绝并给出明确原因。响应必须回显协议版本、表示与处理方式；`contract_test` 响应的 EEDF 策略显式为非物理测试。旧版（无 `phase16c_v1`）请求 `eedf.available=true` 同样拒绝 `auto_strict` 与 `require_*`，只允许显式平均温度近似确认并记录告警；`spectral_consistency` 对旧版响应 `eedf_protocol` 同步校验策略/确认/告警。
4. **内容/代码/配置指纹 `pvdplasmatwin_content_fingerprints_v1`**：流水线记录并校验
   - `package_code_fingerprint()`：安装包 Python 源码内容哈希与版本；
   - `model_asset_fingerprint(asset_root, model_id)`：外部模型资产目录/文件内容哈希、文件数/字节数、可用时的资产版本；指定 `model_id` 时只允许在 `asset_root` 内相对解析（拒绝绝对路径/路径穿越），模型缺失返回 `asset_kind="model_missing"` 且不产生内容哈希，不回退根目录哈希或把 `model_id` 当版本；
   - `arspectwin_code_fingerprint(arspectwin_src)`：只读外部 ArSpecTwin 源码指纹（版本/代码哈希/pyproject 哈希，不导入）；
   - `config_fingerprint(config)`：规范化 JSON 配置哈希；
   - 消费端脚本内容哈希、请求内容哈希与所选资产/代码/配置指纹进入外部消费缓存键与响应校验；批量缓存键同时纳入配置/状态/资产/代码/配置内容指纹，任一内容变化即失效重跑，防止旧谱复用。
5. **严格周期性元数据 `pvdplasmatwin_periodicity_metadata 0.1.0`**：周期性写入 `provenance["periodicity"]`（或 `applicability["periodicity"]`），含 `is_periodic`、`complete_period`、`period_s`、`time_grid_s`、时间跨度、`periodic_converged`、`n_periods_iterated`、`source` 与告警。`complete_period=true` 仅当同时满足：存在显式元数据且 schema/version 匹配、`is_periodic is true`、`complete_period is true`、`periodic_converged is true`、`period_s>0` 且与状态非零时间跨度一致、必需字段 `time_grid_s` 及 `time_grid_start_s`/`time_grid_end_s`/`time_span_s` 与状态一致、`n_periods_iterated`（若声明）为非负整数、且选中的时间索引覆盖全部网格；否则返回 `complete_period=false`、`period_s=null` 并列出原因（如 `periodicity_metadata_missing`、`metadata_schema_invalid`、`metadata_periodic_converged_false`、`selected_time_indices_not_full_grid:k_of_n`）。普通瞬态永不推断为完整周期；脉冲积分仅在严格完整周期时 `applicable=true`，稳态则给出 `steady_time_averaged_available=true` 但不做脉冲积分。
6. **四标准算例与平台闭环**：新增 `pure_ar_steady`、`ar_al_dcms_mode_b`、`ar_cu_dcms_mode_b`、`ar_al_hipims_trapezoid` 四个标准算例（真实后端求解 + 统一 v0.2 导出 + 光谱流水线 + 时间/区域/脉冲聚合 + CSV/JSON），CLI `standard-cases`、`spectral-aline-handoff` 与 Workbench/CLI 同步；标准算例重算当前配置指纹并要求状态 provenance 匹配，自动缓存陈旧时重跑、显式陈旧状态拒绝；流水线摘要的标志由逐记录校验派生并统计适用域声明状态；Workbench 增强状态元数据预览、ZIP 导出、演化图、失败任务重试、外部 EEDF 策略选择、光谱诊断与周期性/脉冲显示、Phase 16C 验证摘要。标准配置 JSON 随包打包使安装后 CLI 可独立运行。
7. **外部只读与边界**：不修改 ArSpecTwin 仓库、不引入运行期依赖、不构建金属 CR；`external_consumer` 仍为独立子进程只读消费。公开标准算例默认使用 `contract_test` 合成协议测试谱（`physical_spectrum=false`），不得作为物理/实验谱；真实物理谱只在本地只读域内子集验证，完整周期因余辉 Te 低于外部声明域保持 BLOCKED；器件级验证保持 BLOCKED。

## 影响

- `state/` 契约文档与测试新增统一语义版本、总量校验/迁移/拒绝、周期性元数据与 Phase 16A 交接适配；manifest 新增可选元数据字段；`SCHEMA_VERSION` 不变（`0.2.0`，语义版本区分）。
- 光谱请求/响应在既有 v0.2 上新增 `phase16c_v1` EEDF 协议段与指纹段，旧 v0.2 请求/响应仍按兼容路径校验；`spectral_pipeline.py` 默认 `auto_strict` 策略，真实含电子群状态在外部消费时需显式确认策略或提供真实支持。
- 批量缓存条目/键纳入指纹，缓存版本保持 `0.2.0` 并在条目中记录指纹；旧缓存因缺少指纹或内容变化自然失效。
- CLI/Workbench 新增命令、控件与验证摘要；标准配置打包进 wheel；CI 新增 Phase 16B/16C 验证、End-to-End 测试与独立 wheel 安装 smoke。
- 不修改放电物理方程、速率、阈值或验证门禁；不修改 ArSpecTwin、不提交受限数据或本机绝对路径。
