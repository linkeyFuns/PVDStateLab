# PlasmaState v0.2 接口契约

- 契约版本：`0.2.0`（`pvdplasmatwin.state.plasma_state.SCHEMA_VERSION`）
- 语义版本：`0.2.0-unified-effective-lumped-neutral-inclusive`（`PLASMA_STATE_SEMANTICS_VERSION`，Phase 16C 统一总量语义；`SCHEMA_VERSION` 保持 `0.2.0`）
- 兼容读取：`0.1.0`、`0.2.0`（`SUPPORTED_LOAD_SCHEMA_VERSIONS`）；`0.1.0` 文件加载时按加法可选扩展迁移并记录 `provenance.schema_migrations`；旧 v0.2 仅基态 `Ar_total_neutral` 语义按统一语义迁移，已声明统一语义但不一致者拒绝
- 实现：[src/pvdplasmatwin/state/](../src/pvdplasmatwin/state/)
- 状态：**已实现并测试**；仅覆盖状态表示/校验/序列化，不代表已有放电求解器。
- 独立性：本契约由 PVDPlasmaTwin 独立定义；**不依赖、不导入 ArSpecTwin**；跨项目协作仅通过 `interop.py`/`spectral_consistency.py` 的版本化文件与只读子进程协议（ADR-0018、ADR-0019）。

---

## 1. 设计原则

1. **自描述**：状态本身携带 `schema_version`、`mode`、`zones`、`applicability`、`provenance`，读取方不需要猜测模型版本或数据来源。
2. **单位显式**：SI 为主；`electron_temperature_eV`、`mean_electron_energy_eV`、EEDF 能量用 eV，`gas_temperature_K` 用 K。字段名带单位后缀，禁止隐式换算。
3. **统一形状**：所有随时间/分区变化的量形状为 `(n_times, n_zones)`。稳态即 `(1, 1)` 的特例。
4. **规范物种**：内部只使用规范物种 ID；别名仅在显式导入/导出边界使用。
5. **有效量显式标注**：集总有效池（如 `Ar*`）必须带 `effective_lumped=true`，不得冒充光谱能级。
6. **安全与可审计**：JSON manifest + NPZ 数组；加载使用 `allow_pickle=False`；来源与假设随状态保存。

---

## 2. PlasmaState 字段

| 字段 | 类型 / 形状 | 单位 | 必需 | 说明 |
|---|---|---|---|---|
| `schema_version` | `str` | — | 是（默认 `0.2.0`） | 写出时等于当前实现版本；加载接受 `0.1.0`/`0.2.0`，不兼容版本报错 |
| `state_id` | 非空 `str` | — | 是 | 状态唯一标识（建议含工况/时间/模型信息） |
| `mode` | `"A" \| "B" \| "C" \| "unspecified"` | — | 是 | A=工艺驱动；B=测量约束；C=数据同化；大小写归一化（A/B/C） |
| `time_s` | `(n_times,)` 一维、非负、严格递增 | s | 是 | 稳态用 `[0.0]`；瞬态必须严格递增 |
| `zones` | `Zone` 序列，非空、ID 唯一 | — | 是 | 当前 MVP 单区；IRM 时为 IR/体区等多区 |
| `species_densities_m3` | `Mapping[str, (n_times,n_zones)]` | m⁻³ | 是 | 重粒子/金属物种密度；键会规范化为规范物种 ID；禁止放电子 `e` |
| `electron_density_m3` | `(n_times,n_zones)` | m⁻³ | 是 | 电子密度，非负 |
| `electron_temperature_eV` | `(n_times,n_zones)` | eV | 是 | 电子温度，严格为正 |
| `mean_electron_energy_eV` | `(n_times,n_zones)` 或 `None` | eV | 否 | 电子平均能量，非负 |
| `eedf` | `EEDF` 或 `None` | — | 否 | 见 §4；当前每个状态最多一个 EEDF（瞬态时代表/参考分布，未来扩展需升版本） |
| `gas_pressure_Pa` | `(n_times,n_zones)` | Pa | 是 | 气体压力，严格为正；当 `gas_density_m3` 存在时校验理想气体闭合 $P=n_g k_B T$（相对容差 `1e-6`） |
| `gas_temperature_K` | `(n_times,n_zones)` | K | 是 | 气体温度，严格为正；动态中性气体状态不得导出为固定常值 |
| `gas_density_m3` | `(n_times,n_zones)` 或 `None` | m⁻³ | 否（v0.2 新增） | 背景中性气体密度；IRM 中为逐区基态 Ar 密度；与 `gas_pressure_Pa`/`gas_temperature_K` 满足 $P=n_g k_B T$ |
| `gas_internal_energy_density_J_m3` | `(n_times,n_zones)` 或 `None` | J·m⁻³ | 否（v0.2 新增） | 单原子气体热内能密度；当与 `gas_density_m3` 同时存在时校验 $u=\frac{3}{2}n_g k_B T$（相对容差 `1e-6`） |
| `electron_groups` | `Mapping[str, Any]` 或 `None` | — | 否（v0.2 新增） | 扩展电子群描述（如 `model="two_group_effective"`、热/冷密度、温度、能量密度）；热+冷密度闭合到 `electron_density_m3`，密度加权温度闭合到 `electron_temperature_eV` |
| `species_totals_m3` | `Mapping[str, (n_times,n_zones)]` | m⁻³ | 否（v0.2 新增，默认 `{}`） | 物种/元素总量（`Ar_total_neutral`、`metal_total_ion` 等）；键仅允许规范物种 ID 或已声明总量键，数组形状一致、非负有限；存在时按 §4.2 统一语义校验，包含有效集总 `Ar*` |
| `level_populations_m3` | `Mapping[str, Mapping[str, (n_times,n_zones)]]` 或 `None` | m⁻³ | 否（v0.2 新增） | 已分辨能级子集（如 Cu 基态/2D/2P）；键必须是规范物种且**禁止 `Ar*`/有效集总物种及 `Ar*` 开头的能级 ID**，数组非负有限 |
| `voltage_V` | `(n_times,n_zones)` 或 `None` | V | 否 | 电压（可为负），有限 |
| `current_A` | `(n_times,n_zones)` 或 `None` | A | 否 | 电流（可为负），有限 |
| `absorbed_power_W` | `(n_times,n_zones)` 或 `None` | W | 否 | 吸收功率，非负、有限 |
| `uncertainty` | `Mapping[str, (n_times,n_zones)]` | 与对应量一致 | 否 | 标准不确定度（1σ）；键命名建议 `electron_density_m3`、`electron_temperature_eV`、`species/Ar+` 等；非负 |
| `applicability` | `Mapping[str, Any]` | — | 否（建议） | 适用域/模型状态/验证等级；例如 `{"status": "demo_only", "validated_domain": null}` |
| `provenance` | `Mapping[str, Any]` | — | 否（强烈建议） | 生产者/版本/时间/输入参数/数据来源/假设；建议含 `producer`、`producer_version`、`created_utc`、`model`、`assumptions`、`data_sources` |

### 2.1 Zone

| 字段 | 类型 | 单位 | 必需 | 约束 |
|---|---|---|---|---|
| `id` | `str` | — | 是 | 非空且全部 Zone 唯一 |
| `volume_m3` | `float` | m³ | 是 | 有限且 > 0 |
| `target_area_m2` | `float \| None` | m² | 否 | 设置时必须有限且 > 0 |
| `wall_loss_area_m2` | `float \| None` | m² | 否 | 设置时必须有限且 > 0 |
| `description` | `str` | — | 否 | 备注 |

### 2.2 形状归一化规则

- 标量输入（0 维）广播到 `(n_times, n_zones)`。
- 一维输入仅在 `n_times == 1` 时按 `n_zones` 解释，或在 `n_zones == 1` 时按 `n_times` 解释；两者都 > 1 时一维输入报错，必须显式传二维数组。
- 二维输入必须严格等于 `(n_times, n_zones)`。
- 所有数组必须有限（无 NaN/Inf）；密度、不确定度、吸收功率非负；电子温度、气压、气温严格为正。

---

## 3. 规范物种与别名

注册表：[src/pvdplasmatwin/state/species.py](../src/pvdplasmatwin/state/species.py)。

| 规范 ID | 角色 | 电荷 | 有效集总 | Phase 1 启用 | 说明 |
|---|---|---|---|---|---|
| `Ar` | `neutral_ground` | 0 | 否 | 是 | Ar 基态 |
| `Ar+` | `ion` | +1 | 否 | 是 | Ar⁺，Phase 1 唯一离子 |
| `Ar*` | `effective_lumped` | 0 | **是** | 可选 | 全局模型有效激发态池；**不是光谱能级**，不得作为能级密度传给 CR/光谱模块 |
| `Al`, `Al+`, `Cu`, `Cu+` | 中性/离子 | 0/+1 | 否 | 否（Phase 1）；**是（Phase 2 Ar–金属模型）** | Phase 2 启用；`phase1_species_issues` 仍只允许纯 Ar 物种以保持 Phase 1 契约测试，Ar–金属模型使用自身物种检查 |

**Phase 2 使用说明（不改变 schema 版本）**：Ar–金属模型导出使用已有 `Ar, Ar+, Al, Al+, Cu, Cu+` 键与 `zones[0].target_area_m2`；`electron_density_m3 = n_Ar+ + n_M+`（两离子准中性）；mode B provenance 记录 `I = e A_t (1+gamma_see) Gamma_t` 靶电流闭合、靶产额/SEE 闭合（合成参数显式 `origin=synthetic`）、双速率数据集，以及 `applicability.metal_spectra_or_cr_included=false`。`plasma_state_contract` 字段/单位/形状/序列化格式均未变更，因此 `SCHEMA_VERSION` 保持 `0.1.0`；新增导出函数与测试见 [metal_model.md](metal_model.md)。

**Phase 3 使用说明（不改变 schema 版本，ADR-0005）**：双区时间分辨 HiPIMS IRM 导出使用 `zones=[IR, bulk]` 与既有 `(n_times, n_zones)` 形状（如 201×2）；`species_densities_m3` 使用 `Ar, Ar+, Al, Al+`（或 Cu/Cu+）；`electron_density_m3` 为逐区两离子之和；`voltage_V/current_A` 为波形采样后两区广播；`absorbed_power_W` 为两区加热功率（两区之和=`P_abs(t)`）；`gas_pressure_Pa/gas_temperature_K` 为两区常值（未解析局部气体温度）；`eedf=None`，因为 v0.1 每状态最多存一个 EEDF，无法表达逐时间×逐区 EEDF（不伪造单一 EEDF）。若未来需要逐时间/逐区 EEDF 或新字段，必须递增 `SCHEMA_VERSION`、更新契约文档/契约测试与 ADR 并给出迁移策略。详见 [irm_model.md](irm_model.md) 与 ADR-0005。

**Phase 4 使用说明（不改变 schema 版本，ADR-0006）**：PlasmaState 仍只承载等离子体放电状态；耦合 Berg 反应溅射时，N₂ 反应气体分压、靶/收集面覆盖率、表面反馈因子（金属产额因子/SEE 因子）、边界输入和迭代收敛信息保存在耦合结果对象与导出状态 `provenance["plasma_surface_coupling"]`、`applicability.surface_coupling` 中；v0.1 无 N/N₂ 物种字段，不伪造字段。如未来需将 N₂/表面覆盖率纳入 PlasmaState，必须递增 `SCHEMA_VERSION`、更新契约文档/测试/ADR 并给出迁移策略。详见 [berg_surface.md](berg_surface.md) 与 ADR-0006。

**Phase 5 使用说明（不改变 schema 版本，ADR-0007）**：模式 C 同化状态使用 `mode="C"`、既有 `PlasmaState v0.1` 字段与 `uncertainty` 映射（ne/Te/Al/Al+ 的 1σ 绝对不确定度）；`power_input` 记为 `mode_C_assimilated_absorbed_power`；观测通道/相对 σ/OES 合成标定/参数估计与协方差/秩与条件数/剖面区间/留出验证/代理元数据/物理精修历史保存在 `provenance["mode_c_assimilation"]`，`applicability` 记录 `assimilation_mode="C"`、`observations_origin="synthetic"`、`surrogate_used` 等。字段/单位/形状/序列化格式未变，`SCHEMA_VERSION` 保持 `0.1.0`；导出模式枚举新增 C（A/B 行为不变）。若未来需要显式观测/代理/表面字段，必须升 schema 版本、更新契约与测试、新增 ADR 并给出迁移策略。详见 [data_assimilation.md](data_assimilation.md) 与 ADR-0007。

**Phase 7 使用说明（不改变 schema 版本，ADR-0009）**：使用本地受限真实数据（NIFS/IEEJ、LXCat Puech、NIFS ALADDIN）与 CC BY 文献靶拟合时，状态仍需经本地 `RateDataset`/`Target` 显式加载；`applicability.data_credibility` 将真实 rate_dataset 组件（evaluated/literature）与仍为合成的 `effective_closures`（及 IRM 的 `waveform`）组件组合，得到 `mixed_synthetic_external_sources`，`physical_validation.status="not_validated"`；`applicability.target_source_class` 补充靶参数来源类。字段/单位/形状/序列化未变，schema 仍为 `0.1.0`。

**Phase 6 使用说明（不改变 schema 版本，ADR-0008）**：`PlasmaState v0.1` 字段/单位/形状/序列化格式均未变。导出状态在既有 `applicability`/`provenance` 扩展元数据：`applicability.data_credibility`（六类来源 + 保守混合可信度，含 components/source_classes/contains_synthetic/status/support_level）、`applicability.model_capability`（机器可读模型能力/适用域/验证状态）、`applicability.physical_validation`（`status="not_validated"`, `validated_domain=null`）、`applicability.uncertainty_status`；`provenance` 增加便携 manifest 引用、数据来源类/许可/哈希、Mode B 靶电流诊断说明、IRM 速率外推标志等。导出模式仍为 A/B/C；新文件适配 `arspec_cr_request v0.1` 是独立 JSON（不改变 PlasmaState schema）。未来若需新增 PlasmaState 字段，仍必须递增 `SCHEMA_VERSION`、更新契约/测试/ADR 并给出迁移策略。

**别名（仅导入/导出边界可用）**：

- `"Ar I"`, `"ArI"`, `"Ar(0)"` → `Ar`
- `"Ar II"`, `"ArII"`, `"Ar II*"` → `Ar+`
- `"Ar*_eff"` → `Ar*`
- `"Al I"/"AlI"` → `Al`；`"Al II"/"AlII"` → `Al+`；`"Cu I"/"CuI"` → `Cu`；`"Cu II"/"CuII"` → `Cu+`
- `"e"`（忽略大小写/空白）→ 电子；电子只放在 `electron_density_m3`

**规则**：

- 状态构造时键会规范化为规范 ID；同一规范 ID 通过不同别名重复出现会报错。
- `species_densities_m3` 中出现 `e` 会报错。
- 未知物种报错，错误消息列出当前注册表。
- `total_argon_density_m3()` = `Ar + Ar* + Ar+`（全部氩核密度）；`total_element_density_m3(element)` 按元素求和。

---

## 4. EEDF 契约

实现：[src/pvdplasmatwin/state/eedf.py](../src/pvdplasmatwin/state/eedf.py)。

| 字段 | 类型 | 单位 | 说明 |
|---|---|---|---|
| `energy_eV` | 一维 float 数组，≥2 点、非负、严格递增 | eV | 能量网格 |
| `probability_per_eV` | 一维 float 数组，与能量等长、非负、有限 | eV⁻¹ | 能量概率密度 $f(E)$ |
| `source` | `str` | — | 如 `"maxwellian"`、`"tabulated"`、`"unspecified"` |
| `description` | `str` | — | 生成/来源备注 |

**归一化**：$\int f(E)\,dE = 1$（梯形积分），容差 `1e-6`；构造时校验，**不静默重归一化**。`EEDF.integral` 返回积分值，`EEDF.mean_energy_eV = ∫ E f(E) dE`。

**Maxwell 构造**：`maxwellian_eedf(Te_eV)` 使用
$f(E)=\frac{2}{\sqrt{\pi}}\frac{\sqrt{E}}{T_e^{3/2}}e^{-E/T_e}$，
默认在 $[0,30T_e]$ 上取 600 点、用二次映射在 $E\to0$ 附近加密（保证梯形积分平均能量准确），并数值归一化到积分 1；平均能量 $\langle E\rangle = 1.5T_e$。

**边界**：Phase 1 全局模型输出 Maxwell EEDF；更复杂的非 Maxwell 表格由后续版本通过同一 `EEDF` 对象与 `source` 字段接入。当前一个状态仅容纳一个 EEDF；若 Phase 3 需要逐时间/逐分区 EEDF，须升 schema 版本并写 ADR。

---

## 4.1 v0.2 加法扩展与迁移（ADR-0018）

v0.2 仅新增可选字段，不改变既有字段的单位、形状或语义：

- **动态气体状态**：Phase 15 IRM 扩展态导出 `gas_density_m3`、逐时间/逐区的 `gas_temperature_K`、`gas_pressure_Pa`（由理想气体闭合计算）与 `gas_internal_energy_density_J_m3`；不再用固定参数覆盖动态气体温度/压力。固定参数记录在 `provenance.integrated_extension_state_export.dynamic_gas_parameters` 并显式注明未用于动态工况。
- **有效 Ar\* 池**：`species_densities_m3["Ar*"]` 表示有效集总池（`effective_lumped=true`），绝不出现在 `level_populations_m3`，且 `electron_groups`/`species_totals_m3` 不改变其有效池语义。
- **冷热双群电子**：`electron_groups` 支持 `model="two_group_effective"`，至少包含 `hot_density_m3`、`cold_density_m3`、`hot_temperature_eV`、`cold_temperature_eV`，可选成对 `hot_energy_density_J_m3`/`cold_energy_density_J_m3`；校验非负、密度闭合（相对容差 `1e-6`）、温度闭合及能量闭合（与 `1.5 e n T` 相对容差 `1e-6`）。双群电子不再在 `species_densities_m3` 中重复计数。
- **物种总量**：`species_totals_m3` 记录 `Ar_total_neutral`、`metal_total_neutral`、`metal_total_ion` 等；键必须是规范物种或已声明的总量名，数组必须非负有限且形状为 `(n_times,n_zones)`；其统一语义与校验见 §4.2。
- **能级子集**：`level_populations_m3` 只允许已分辨的真实能级（如 `Cu: 2S1_2_ground, 2D5_2, 2D3_2, 2P`）；有效 `Ar*` 禁止映射为真实能级。
- **旧版本迁移**：加载 `0.1.0` 时按 `strategy="additive_optional_extensions_absent_in_source"` 迁移到 `0.2.0`，在 `provenance["schema_migrations"]` 记录源/目标版本与 UTC 时间，并设置 `provenance["migrated_from_schema_version"]`/`provenance["migrated_to_schema_version"]`；旧字段原样读取，不伪造新增字段。

## 4.2 Phase 16C 统一 v0.2 语义、迁移与周期性元数据（ADR-0019）

`SCHEMA_VERSION` 保持 `0.2.0`；新增语义版本 `PLASMA_STATE_SEMANTICS_VERSION="0.2.0-unified-effective-lumped-neutral-inclusive"`，写入 manifest 顶层 `plasma_state_semantics_version` 与 `species_totals_semantics`；消费端在 provenance 未显式记录时按当前统一语义版本解释，旧语义迁移/Phase 16A 适配在 provenance 中记录来源与策略。

### 4.2.1 统一总量语义

- 对元素 $E$：

$$n_{\mathrm{neutral}}(E)=\sum_{s\in E,\ z_s=0} n_s\quad(\text{包含有效集总 }\mathtt{Ar^*}),\qquad
n_{\mathrm{ion}}(E)=\sum_{s\in E,\ z_s>0} z_s n_s,\qquad
n(E)=n_{\mathrm{neutral}}(E)+n_{\mathrm{ion}}(E).$$

- 若存在元素 $E$ 的已分辨中性能级子集 `level_populations_m3[E]`（当前为 Cu），则该元素中性总量由该子集全部能级布居之和替代中性物种求和：$n_{\mathrm{neutral}}(E)=\sum_{\ell\in E} n_{E,\ell}$（`species_densities_m3["Cu"]` 约定为基态，能级子集包含基态与激发态，不重复叠加）。
- `metal_total_neutral`/`metal_total_ion` 为 Al 与 Cu 对应总量之和。`species_totals_m3` 允许键仅限规范物种 ID（值与 `species_densities_m3` 对应项一致）与已声明总量键（`Ar_total_neutral/ion/total`、`Al_*`、`Cu_*`、`metal_total_neutral/ion`）；未知聚合键报错。
- 存在 `species_totals_m3` 时，`_validate_species_totals_semantics` 逐时/逐区校验（相对容差 `1e-6`，`atol=1e-12`）；声明统一语义但不一致的 manifest 直接拒绝，不静默改写。
- 有效 `Ar*` 仍是 `effective_lumped=true` 中性池（包含在元素中性/总核总量中），但绝不进入 `level_populations_m3`，也不映射为任何真实光谱能级；`level_populations_m3` 拒绝 `Ar*`、所有 `effective_lumped` 物种及 `Ar*` 前缀能级 ID。
- 旧 v0.2 manifest 未声明统一语义且 `Ar_total_neutral` 仅闭合到基态 Ar（不含有效 `Ar*`）时，加载器按统一语义重算总量并在 `provenance["plasma_state_semantics"]` 记录 `from_semantics_version`/`to_semantics_version`/`strategy`/差异，同时追加 `schema_migrations`；不再满足旧式仅基态数值的旧 manifest 仅作 metadata-only 标记迁移，不伪造总量。已声明当前统一语义版本的 manifest 加载时不再改写 `provenance`（不注入带时间戳的迁移记录），保证保存/加载前后规范化请求身份与缓存键确定一致。
- Phase 16A 周期交接文件（`pvdplasmatwin_phase16a_periodic_state_handoff 0.1.0`）由 `interop.validate_phase16a_handoff` / `load_phase16a_handoff` 严格只读校验（指纹哈希、双区/时间网格、`Ar*` 守卫），`phase16a_handoff_to_plasma_state` 转换为统一 v0.2 状态并重算总量、写入周期性元数据；不导入 A 线代码。

### 4.2.2 严格周期性元数据

- schema：`pvdplasmatwin_periodicity_metadata 0.1.0`，存放于 `provenance["periodicity"]`（读取兼容 `applicability["periodicity"]`）：`is_periodic`、`complete_period`、`period_s`、`time_grid_s`、`time_grid_start_s`/`time_grid_end_s`/`time_span_s`、`periodic_converged`、`n_periods_iterated`、`source`、`warnings`。
- 消费端 `periodicity.resolve_state_periodicity(state, selected_time_indices)` 仅在以下条件全部满足时返回 `complete_period=true`：元数据显式存在且 `schema="pvdplasmatwin_periodicity_metadata"`/`schema_version="0.1.0"` 受支持；`is_periodic is true`、`complete_period is true`、`periodic_converged is true`；`period_s` 为有限正数且与状态非零时间跨度一致（相对容差 `1e-6`）；必需字段 `time_grid_s` 与状态网格形状/有限性/数值一致，且 `time_grid_start_s`/`time_grid_end_s`/`time_span_s` 均声明并与状态一致；`n_periods_iterated` 若声明必须为非负整数；选中的时间索引覆盖全部时间网格且无越界。
- 任一条件不满足时返回 `complete_period=false`、`period_s=null` 并列出原因（`periodicity_metadata_missing`、`metadata_schema_invalid`、`metadata_schema_version_unsupported`、`metadata_is_periodic_not_true`、`metadata_periodic_converged_missing`/`_not_boolean`/`_false`、`metadata_complete_period_not_true`/`_false`、`metadata_period_s_*`、`metadata_n_periods_iterated_invalid`、`metadata_time_grid_*`、`state_time_span_*`、`selected_time_indices_not_full_grid:k_of_n`、`selected_time_index_out_of_range`）。普通瞬态不得推断为完整周期。

### 4.2.3 EEDF/电子群消费协议（不改变 PlasmaState schema）

`state.electron_groups` 与 `state.eedf` 在光谱请求中映射到 `phase16c_v1` 协议（详见 [phase16c_platform.md](phase16c_platform.md) 与 ADR-0019）：表示 `scalar_mean_temperature_only`/`tabulated_eedf`/`two_group_effective`/`tabulated_eedf_plus_two_group_effective` 必须与真实支持标志及数据一致；平均温度近似不是真实 EEDF 支持；消费策略默认 `auto_strict`，禁止静默忽略电子群。

## 5. 校验规则汇总

构造 `PlasmaState` 与调用 `validate()` 时检查：

- `schema_version` 为当前实现版本 `0.2.0`；加载允许 `SUPPORTED_LOAD_SCHEMA_VERSIONS=("0.1.0","0.2.0")`；`state_id` 非空；`mode` 合法；
- `time_s` 非空、非负、有限，瞬态严格递增；
- 至少一个 `Zone`，ID 唯一，`volume_m3 > 0`，可选面积 > 0；
- 物种映射非空，键经规范化、禁止 `e`、禁止别名重复、未知物种报错；
- 所有数组形状为 `(n_times, n_zones)`，有限；非负/正值约束见 §2；
- 可选电学数组形状一致；`absorbed_power_W ≥ 0`；
- `uncertainty` 每项形状一致且非负；
- `eedf` 若存在必须是合法 `EEDF`；
- v0.2 扩展字段：气体密度/内能闭合、`electron_groups` 双群密度/温度/能量闭合、`species_totals_m3` 形状/键集合与非负有限、统一总量语义校验（有效 `Ar*` 计入中性/元素总量、能级子集替代中性求和、电荷加权离子总量）、`level_populations_m3` 规范物种且禁止有效集总/`Ar*` 能级。
- v0.2 迁移与周期性：旧 v0.1 加法迁移；旧 v0.2 仅基态 `Ar_total_neutral` 语义迁移或 metadata-only 标记；已声明统一语义但总量不一致拒绝；周期性元数据 schema 与字段由 `periodicity.py` 生成/解析（§4.2）。
---

## 6. 序列化布局（JSON manifest + NPZ）

实现：[src/pvdplasmatwin/state/io.py](../src/pvdplasmatwin/state/io.py)。

`save_plasma_state(state, path)`：

- `path` 以 `.json` 结尾，或为目录（写入 `plasma_state.json`），或以无后缀前缀（自动补 `.json`）。
- 写出 `<stem>.json` 与 `<stem>.npz`；`save_plasma_state` 返回 manifest 路径。
- NPZ 键：
  - `time_s`
  - `electron_density_m3`、`electron_temperature_eV`、`gas_pressure_Pa`、`gas_temperature_K`
  - 可选：`mean_electron_energy_eV`、`voltage_V`、`current_A`、`absorbed_power_W`
  - `species/<canonical_id>`（如 `species/Ar+`）
  - `uncertainty/<name>`（如 `uncertainty/electron_density_m3`、`uncertainty/species/Ar+`）
  - `eedf/energy_eV`、`eedf/probability_per_eV`（若有 EEDF）
  - 可选 v0.2：`electron_groups/<key>`、`species_totals/<label>`、`level_populations/<species>/<level>`
- manifest 包含：`kind: "PlasmaState"`、`schema_version`、`written_utc`、`state_id`、`mode`、`arrays_file`、`zones`、`fields`（每字段的 NPZ 键/形状/单位）、`species`（ID/NPZ 键/形状/单位）、`uncertainty`、`eedf`（键/来源/归一化说明）、`applicability`、`provenance`；v0.2 manifest 另含 `plasma_state_semantics_version` 与 `species_totals_semantics`（统一语义声明）。周期性状态在 `provenance.periodicity`（或 `applicability.periodicity`）携带 `pvdplasmatwin_periodicity_metadata 0.1.0`。
- 读取：`load_plasma_state(path)` 使用严格 JSON 解析（拒绝 `NaN`/`Infinity` 常量），校验 `kind`/`schema_version`、数组文件存在性、每个数组键与形状，使用 `np.load(..., allow_pickle=False)`，检查统一总量语义，并重新构造 `PlasmaState` 触发完整校验。
- `0.1.0` 文件按 §4.1 加法迁移并记录迁移 provenance；未声明统一语义的旧 v0.2 文件按 §4.2 迁移仅基态 `Ar_total_neutral` 或标记 metadata-only 迁移；已声明统一语义但总量不一致或不兼容的 `schema_version`/`kind` 明确报错；不使用静默猜测式迁移。

示例（截断）：

```json
{
  "kind": "PlasmaState",
  "schema_version": "0.1.0",
  "state_id": "demo-synthetic-ar-steady",
  "mode": "A",
  "arrays_file": "plasma_state.npz",
  "zones": [{"id": "chamber", "volume_m3": 0.01, "target_area_m2": 0.005, "wall_loss_area_m2": 0.05}],
  "fields": {
    "time_s": {"npz_key": "time_s", "shape": [1], "unit": "s"},
    "electron_density_m3": {"npz_key": "electron_density_m3", "shape": [1, 1], "unit": "m^-3"}
  },
  "species": [{"id": "Ar", "npz_key": "species/Ar", "shape": [1, 1], "unit": "m^-3"}],
  "eedf": {"npz_key_energy_eV": "eedf/energy_eV", "npz_key_probability_per_eV": "eedf/probability_per_eV", "source": "maxwellian", "normalization": "integral probability_per_eV d(energy_eV) = 1"},
  "applicability": {"status": "demo_only"},
  "provenance": {"producer": "pvdplasmatwin", "assumptions": ["Synthetic placeholder ..."]}
}
```

---

## 7. 公共 API 与 CLI

```python
from pvdplasmatwin.state import (
    SCHEMA_VERSION, PLASMA_STATE_SEMANTICS_VERSION, SPECIES_TOTALS_SEMANTICS,
    PlasmaState, Zone, EEDF, maxwellian_eedf,
    save_plasma_state, load_plasma_state, recompute_unified_species_totals,
    canonical_species_id, phase1_species_issues,
)
```

CLI：

```bash
python -m pvdplasmatwin.cli info
python -m pvdplasmatwin.cli demo-state --output out/plasma_state.json
python -m pvdplasmatwin.cli validate-state out/plasma_state.json
```

`demo-state` 产物是明确标记的 `demo_only` 合成占位状态，不代表物理放电结果。

---

## 8. 版本演进规则

- `MAJOR`：删除字段、改变字段语义/单位、改变数组形状约定、改变 EEDF 归一化口径。
- `MINOR`：新增可选字段/可选数组（旧读取方可忽略但必须经版本检查），新增规范物种，新增序列化键。
- `PATCH`：校验/文档/错误消息修正，不改变有效数据布局。
- 任何契约修改：更新本文档 + 递增 `SCHEMA_VERSION` + ADR + 契约测试；加载器对不兼容版本必须明确拒绝而非静默解释。
- 兼容旧 manifest 时提供迁移函数/脚本，不修改历史文件。

---

## 9. 尚未包含 / 后续接口（非当前承诺）

- **W4 已提供有限导出**：`pvdplasmatwin.export.steady_to_plasma_state` / `transient_to_plasma_state` 将纯 Ar/金属/HiPIMS 结果映射为 PlasmaState v0.2（模式 A/B/C、物种/EEDF/适用域/来源/周期性元数据），映射细节见 [export_and_ui.md](export_and_ui.md)、[phase16b_pvd_spectral_workbench.md](phase16b_pvd_spectral_workbench.md) 与 [phase16c_platform.md](phase16c_platform.md)。
- **跨仓库文件适配**：`interop.py` 提供 `arspec_cr_request v0.2` 文件适配与 Phase 16A 交接适配，`spectral_consistency.py` 校验固定电荷态响应，`spectral_pipeline.py` 以只读子进程调用外部消费脚本；本包仍不导入、不修改 ArSpecTwin，不引入运行期依赖（ADR-0018、ADR-0019）。
- **无观测/波形容器**：电学 V/I 仅作为 `PlasmaState` 可选字段；波形 CSV 通过 `discharge/waveform_io.py` 导入为求解器输入。
- **无逐时间/逐分区 EEDF 数组**：状态最多一个 `eedf` 对象；双群电子以 `electron_groups` 扩展描述，不重复计数；更一般逐时/逐区分布需后续 schema 演进。
- **无金属 CR/光谱字段**：`Al/Al+/Cu/Cu+` 为金属放电/混合背景电荷账本物种；不构建金属 CR/Al/Cu 谱线，光谱支持另立任务。
