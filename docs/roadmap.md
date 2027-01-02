# 开发路线图（Phase 0–16C）

更新：2027-01-02。当前状态：**Phase 0–16C 已交付（Phase 1–5 合成基准范围；Phase 6–16C 软件/协议/模块级真实数据/模型/平台范围；器件级验证保持 BLOCKED）：Phase 1 纯 Ar 0D 全局模型、Phase 2 Ar–Al/Cu DCMS + 模式 B、Phase 3 双区 HiPIMS IRM + 周期波形、Phase 4 Berg 反应溅射迁移与 PlasmaState 双向耦合、Phase 5 模式 C 合成多观测同化/UQ/受限域代理/工艺窗口优化、Phase 6 数据可信度/物理审查/标准配置与 CSV 波形/统一科研工作台/ArSpec 文件适配/工程收口、Phase 7–15 真实物理数据/独立基准/可信度与碰撞网络/跨仓库固定电荷态光谱/自适应有效工况域（见各阶段记录），Phase 16B PVD 光谱与工艺工作台（PlasmaState v0.2 加法契约与动态气体导出、固定电荷态光谱 v0.2 严格协议与混合 Ar–Al/Cu 背景、多时间点双区光谱流水线、批量编排/缓存/恢复、Workbench 六模块与 CLI/UI 一致性），Phase 16C Platform（统一 PlasmaState v0.2 语义与 Phase 16A 交接迁移、EEDF/双群电子严格消费协议、内容/代码/配置指纹与缓存失效、严格周期性元数据、四标准算例时间/区域/脉冲光谱流水线、Workbench 任务恢复/诊断图/导出增强与 CI/可安装性/快速开始/端到端回归）；无下一阶段自动启动，器件级验证与后续扩展需用户另行确认**。

> **边界**：Phase 1–5 所有验证均使用内置**合成**速率/靶/表面/波形/观测数据、合成 Al/Cu 靶闭合参数与合成波形/解析参考；未使用真实 Ar/Al/Cu 数据、未使用真实 HiPIMS 波形、未进行真实装置定量验证；文献范围仅用于量级/趋势合理性核对。Phase 1 G1：合成/解析基准范围通过；Phase 2 G2：`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`（[validation_phase2.md](validation_phase2.md)）；Phase 3 G3：`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`（[validation_phase3.md](validation_phase3.md)）；Phase 4 G4：`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`（[validation_phase4.md](validation_phase4.md)）。Phase 4 默认 N₂–Al/AlN (z=1) 表面参数全部为合成有效值，legacy O₂ z=2 仅作迁移回归；Phase 5 全部观测（电学电流诊断、Ar OES 代理、金属吸收密度）、OES 任意单位标定、噪声、参数与留出工况均为合成基准，代理仅受限域搜索加速并物理精修，未训练端到端黑箱；未使用真实实验数据/真实 OES 标定/真实装置验证/闭环控制；Phase 3 余辉 Te 低于 W1 合成适用域标记 1 eV 的部分为数值外推并已显式标注。开放项：真实 Ar/Al/Cu/N₂ 数据与 OES 标定、真实 HiPIMS 波形与真实装置验证、详细 N₂ 化学、脉冲分辨表面耦合、脉冲/反应溅射 Mode C 同化、金属 CR/光谱（另立任务）。

## 已确认决策

1. 原 `PVDStateLab` 仓库改名为 `PVDPlasmaTwin`，旧版本标签 `pvdstatelab-v0.1.0`，旧代码归档 `legacy/pvdstatelab/`。
2. Phase 1 独立开发，不依赖、不调用、不导入 ArSpecTwin；未来协作仅走版本化文件契约，另立任务设计。
3. Phase 1 接受 `Ar / Ar+ / e + Maxwell EEDF`，`Ar*` 作为可选的 `effective_lumped` 有效池（不是光谱能级）。
4. Al/Cu 金属 CR 与光谱另立任务；Phase 2 完成金属放电状态、模式 B 电学约束、UQ/可辨识性，不包含金属 CR/光谱。
5. Phase 3 采用双区 0D 还原 IRM + 周期波形 + 显式 SEE 加热/稀薄化/自溅射有效闭合；时间分辨双区导出复用 `PlasmaState v0.1`（`eedf=None`，不升版，ADR-0005）。
6. Phase 4 将 legacy Berg 迁入 `surface/`（N₂–Al/AlN z=1 合成默认 + legacy O₂ 回归）；PlasmaState 提供离子通量/能量/IR-bulk 稀薄化并接收表面金属产额/SEE 反馈；稳态双向耦合；`PlasmaState v0.1` 不新增 N/N₂ 字段（N₂/覆盖率/反馈存于耦合 provenance/结果，ADR-0006）。
7. Phase 5 采用模式 C 合成多观测同化（电学 + Ar OES 代理 + 金属吸收密度）、渐进融合秩/不可辨识报告、UQ、留出 DC 工况验证；代理为受限参数盒 Chebyshev 响应面（仅搜索/剖面加速，最终物理精修/校验，禁止端到端黑箱）；`PlasmaState v0.1` 扩展 mode C 导出且 schema 不变（ADR-0007）；仿真层工艺窗口优化；无真实设备/闭环。
8. Phase 16B 采用 `PlasmaState v0.2` 纯加法契约（动态气体密度/内能、双群电子、物种总量、已分辨能级子集；旧 v0.1 可迁移加载）与固定电荷态光谱 v0.2 协议（规范化请求身份哈希、全部离子电荷账本、混合背景保留真实 `ne`、严格非有限/身份/数据版本/适用域校验、约束残差与被替换方程外部源汇分离）；不构建金属 CR、不把有效 `Ar*` 映射真实能级、不修改 ArSpecTwin 仓库（ADR-0018）。
9. Phase 16C 统一 `PlasmaState v0.2` 语义（`Ar_total_neutral` 包含有效 `Ar*`、金属能级子集替代求和、元素总量电荷加权）与 Phase 16A 交接迁移，保持 `SCHEMA_VERSION=0.2.0` 并增加语义版本；EEDF 协议 `phase16c_v1` 严格区分真实 EEDF/双群支持与平均温度近似（策略默认 `auto_strict`）；指纹 schema `pvdplasmatwin_content_fingerprints_v1` 与缓存版本 `0.2.0`；周期性元数据 `pvdplasmatwin_periodicity_metadata 0.1.0` 仅显式一致且全网格选择时允许完整周期/脉冲积分；四个标准算例（纯 Ar/Ar–Al DCMS/Ar–Cu DCMS/Ar–Al HiPIMS）与 Workbench/CLI/CI/可安装性收口（ADR-0019）。
5. 本项目为多 Agent 协作项目：以 `AGENTS.md`、`PlasmaState` 契约、阶段闸门与 PR 模板约束协作。

## 阶段状态

| 阶段 | 目标 | 状态 | 主要交付 |
|---|---|---|---|
| Phase 0 | 仓库改名、归档、规范、契约、CI | **已完成** | `pvdplasmatwin` 包、PlasmaState v0.1、契约测试、`AGENTS.md`/`CONTRIBUTING.md`、路线图/ADR、CI |
| Phase 1 | 纯 Ar 0D 全局模型 MVP | **完成（W1–W5；合成/解析基准范围）** | W1：速率数据/哈希/许可/摄取/Maxwell 积分；W2：模型核心、壁面闭合、Jacobian、守恒诊断；W3：稳态/瞬态求解、扫描、累计守恒追踪、一致性与容差/步长敏感性；W4：PlasmaState 导出（模式 A/B）、CLI 案例、最小 Streamlit 工作区与 AppTest；W5：`scripts/run_validation.py` 9/9 检查、4 图/表/4 导出状态、有限域登记、`validation_summary.json` 与 `results/phase1_report.md` |
| Phase 2 | Ar–Al/Cu DCMS 与模式 B | **完成（合成基准范围；G2 `PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`）** | 五态 Ar–金属 0D 模型；合成 Al/Cu 电离速率与靶产额/SEE 闭合；模式 B DC V/I 映射；稳态/瞬态/扫描；PlasmaState 金属导出与 CLI；有界 NLS/UQ/可辨识性与电学单源不可辨识反例；验证脚本/报告/有限域表；金属 CR/光谱另立任务 |
| Phase 3 | HiPIMS IRM | **完成（合成基准范围；G3 `PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`）** | 双区 0D IRM（IR/bulk）；周期 V(t)/I(t) 波形；显式二次电子鞘层加热拆分；气体稀薄化有效闭合；自溅射；周期稳态收敛与脉冲能量闭合；低/基准/高功率趋势与文献量级核对；时间分辨双区 PlasmaState v0.1 导出（`eedf=None`）；CLI `hipims-periodic` |
| Phase 4 | Ar–N₂–Al 反应溅射 | **完成（合成基准范围；G4 `PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`）** | 迁入 Berg 表面模块、双向耦合、迟滞与工艺窗口、legacy 回归 |
| Phase 5 | 模式 C 数据同化与代理/工艺窗口 | **完成（合成基准范围；`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`）** | 电学电流 + Ar OES 代理 + 金属吸收密度渐进融合；真值恢复；留出 DC 工况验证；协方差/轮廓/MC UQ；电学单源平坦无界 vs 全融合有界；受限域 Chebyshev 代理误差/加速 + 物理精修；Mode C PlasmaState 导出（mode C/uncertainty/provenance，schema v0.1）；仿真层 N₂ 工艺窗口优化 |
| Phase 6 | 物理可信度与软件可用性收敛 | **完成（数值/软件范围；物理验证 BLOCKED；`PASS_FOR_NUMERICAL_AND_SOFTWARE_SCOPE_PHYSICAL_VALIDATION_BLOCKED`）** | W6.1 数据需求/来源分类/混合可信度/外部资产显式选择；W6.2 物理审查/一致性检查/能力声明；W6.3 标准化配置/CSV 波形/运行记录/文献基准阻塞门；W6.4 统一 Streamlit 工作台；W6.5 ArSpec CR 文件适配规范与样例；W6.6 工程/CI/文档/版本收口与许可建议 |

轮次估算（按 6–12 h 集中收口轮）：Phase 1 约 2–3 轮；Phase 2 约 2–3 轮；Phase 3 约 3–4 轮；之后各 2–3 轮。实际以阶段闸门为准。

---

## Phase 0 交付清单（本次）

- [x] GitHub 仓库改名 `PVDPlasmaTwin`，旧快照标签 `pvdstatelab-v0.1.0`。
- [x] 旧 PVDStateLab 代码/文档/结果整体归档到 `legacy/pvdstatelab/`，新主线零导入。
- [x] 新包 `src/pvdplasmatwin/`、`pyproject.toml`、CI、PR 模板、`.gitattributes`/`.editorconfig`/`.gitignore`。
- [x] `PlasmaState v0.1`：物种注册表、EEDF、状态校验、JSON+NPZ I/O、CLI `info/demo-state/validate-state`。
- [x] 契约与协作文档：`docs/plasma_state_contract.md`、`docs/architecture.md`、`AGENTS.md`、`CONTRIBUTING.md`、ADR-0001..0003、`docs/data_provenance.md`。
- [x] 契约测试与 CLI 测试；CI 在 `main`/PR 上运行。

**Phase 0 明确未做**：任何放电物理求解器、速率/截面数据、功率/电学模型、Streamlit 工作区、ArSpecTwin 适配器。

---

## Phase 1：纯 Ar 0D 全局模型（已完成，合成/解析基准范围）

**定位**：纯 Ar 放电物理基准（DC/稳态优先，含瞬态与功率/气压扫描），不是完整真实磁控溅射装置模拟。

### 规划模型最小集

- 物种：`Ar`、`Ar+`、`e`；`Ar*` 可选集总有效池（显式标注 `effective_lumped=true`），用于步进电离/有效激发能量损失闭合。
- 电子能量：Maxwell EEDF（`maxwellian_eedf(Te)`），速率系数由截面/速率表对 EEDF 积分；`PlasmaState.eedf` 输出同一 EEDF 与 `eedf_source`。
- 粒子平衡：电子碰撞电离、可选步进电离、壁面损失（Bohm 通量 + 有效壁面损失面积/约束因子）；准中性约束；中性气体采用明确声明的储气层或补给/抽气平衡，并在文档说明闭合边界。
- 电子能量平衡：吸收功率 − 非弹性损失（电离/激发）− 弹性损失 − 壁面能量损失；如用 `P_abs` 输入则不再重复叠加二次电子加热（避免能量重复计数）。
- 模式 A：`P_abs` 或 `η_abs·P_supply` 正向预测；模式 B：Phase 1 只接 DC 平均 V/I 的最小电学入口，波形留到 Phase 2/3。
- 求解：稳态求根 + 瞬态积分；功率/气压扫描；`PlasmaState` 输出；CLI 案例；最小 Streamlit 工作区。

### 工作包（可并行派发给不同 Agent）

1. **[x] W1 速率数据与积分器（已完成）**：`src/pvdplasmatwin/data/rates.py`、`ingest.py`；manifest/数据哈希与许可闸门；本地 `data_local/` 摄取（`ingest-rates`）；Maxwell/任意归一化 EEDF 速率积分；内置明确标记的合成 Ar 基准数据集（非真实原子数据）；`rates` CLI；`docs/rate_data.md`；测试 `tests/data/*`。W1 不包含全局模型物理解算。
2. **[x] W2 全局模型核心（已完成）**：`src/pvdplasmatwin/discharge/global_ar.py`、`power.py`；约化 Ar/Ar+/e + Maxwell EEDF 与可选有效 Ar* 池；电子/基态/Ar*/能量平衡、Bohm 壁面闭合、线性储气层交换；半解析 Jacobian（仅 dk/dTe 中心差分）；`GlobalModelDiagnostics` 逐点闭合；DC `η|V|I` 功率换算；`docs/global_model.md`；测试 `tests/discharge/*`。W2 不包含生产稳态/瞬态求解器（W3）。
3. **[x] W3 求解与验证（已完成）**：`src/pvdplasmatwin/discharge/solver.py`；对数状态有界稳态求解（生成初值 + 精修 + 线性稳定性）、稳态参数扫描（续算 + 失败行记录）、瞬态对数/物理坐标积分与 4 个累计守恒状态、`steady_transient_consistency`、求解器容差/步长敏感性测试；`docs/solver.md`；测试 `tests/discharge/test_solver.py`。
4. **[x] W4 输出与界面（已完成）**：`src/pvdplasmatwin/export.py`（模式 A/B 导出、provenance/applicability/可选 uncertainty、稳态 EEDF/瞬态无 EEDF）；CLI `global-steady`/`global-transient`/`global-scan`/`app`；最小 Streamlit 工作区（`app.py`、`app/streamlit_app.py`）与 Plotly 图；`docs/export_and_ui.md`；测试 `tests/test_export.py`、CLI 扩展、`tests/test_app.py`。
5. **[x] W5 验证与闸门（已完成）**：`scripts/run_validation.py`（约 10 s）生成 `results/validation_summary.json`、`results/phase1_report.md`、4 张图、验证表、4 个导出状态；6 个合成/解析有限域 + 5 项排除；G1 在合成/解析基准范围内通过；真实 Ar 数据核对与真实装置验证明确列为开放项。

Phase 1 的开放项（真实 Ar 数据摄取与核对、真实装置验证）仍为独立开放任务，继续仅在有限域内声明可用。

---

## Phase 2：Ar–Al/Cu DCMS 与模式 B（已完成，合成基准范围）

**定位**：在纯 Ar 0D 全局模型基础上加入 Al/Cu 金属放电状态、金属电离与能量损失、靶通量/溅射/二次电子有效闭合、DC 模式 B 电学约束，以及可复跑 UQ/可辨识性反例；不含波形/HiPIMS、金属 CR/光谱、反应溅射。

### 交付清单

- [x] **P2-1 数据资产**：`ar_metal_synthetic_rate_benchmark_v0.1`（Al/Cu 电离，LF sha256 `50de6537…`）与 `ar_metal_synthetic_targets_v0.1.json`（Al/Cu 产额/SEE 闭合，显式 `synthetic`）；加载器/测试。
- [x] **P2-2 模型核心**：`discharge/global_ar_metal.py`：状态 `[n_Ar, n_Ar+, n_M, n_M+, w_e]`，准中性 `n_e=n_Ar+ + n_M+`，双离子 Bohm 壁面损失，靶离子通量/溅射源，金属电离损失与金属损失闭合，逐点守恒诊断，有限差分 Jacobian。
- [x] **P2-3 模式 B 与求解**：`dcms_electrical_operating_point`（`E_i=V_p-V_target`（对地参考）、`γ_se`、`Γ_t=I/[eA_t(1+γ)]`、`P_abs=η_abs|V|I`）；`discharge/metal_solver.py`（对数稳态、电压扫描、BDF 瞬态+7 累计闭合状态）。
- [x] **P2-4 导出与 CLI**：`metal_steady_to_plasma_state`、`metal_transient_to_plasma_state`（`Ar/Ar+/M/M+`，模式 B 双恒等式校验，provenance）；CLI `metal-steady`/`metal-transient`/`metal-scan`。
- [x] **P2-5 推理/UQ**：`inference/least_squares.py`（有界 NLS、SVD 秩/条件数/相关、轮廓似然）、`uq.py`（局部弹性/一阶传播）、`electrical_identifiability.py`（电学单源反例与 Te 恢复秩 2）。
- [x] **P2-6 验证与闸门**：`scripts/run_phase2_validation.py` 8/8 PASS、`results/phase2_report.md`、`phase2_validation_summary.json`、4 图、表、3 导出状态、6 域 + 7 排除有限域登记；`docs/metal_model.md`、`docs/inference_uq.md`、`docs/validation_phase2.md`、ADR-0004、CI/治理测试。

### 暂定验收阈值（Phase 2 冻结）

- 稳态粒子/金属/Ar 核/电子能量缩放逐点闭合 `< 1e-12`，求解相对残差 `< 1e-8`，线性稳定，Te 在合成适用域 [1,5] eV；
- 模式 B `P_abs=η|V|I` 与 `I=eA_t(1+γ)Γ_t` 相对误差 `< 1e-12`；
- 瞬态累计闭合 `< 1e-8`，末态相对稳态偏差 `< 1e-5`（0.1 s BDF 案例）；
- Jacobian 步长一致性 `< 1e-5`，最大实部特征值 `< 0`；
- 电学单源反例：2 参数/1 电学观测 Jacobian 秩 1、轮廓似然平坦、1σ 区间无界且两对简并参数给出不同 Te/金属离子份额；加入 Te 观测后秩 2 且给出有限下界；
- 有限域登记完成；不宣称真实材料/装置验证。

**G2 状态**：`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`（2026-12-30，脚本 8/8）；开放项：真实 Al/Cu 数据、真实装置验证、金属 CR/光谱（另立任务）；Phase 3、Phase 4 与 Phase 5 均已在用户确认后完成（见 [validation_phase3.md](validation_phase3.md)、[validation_phase4.md](validation_phase4.md)、[validation_phase5.md](validation_phase5.md)）；主线规划收口。

### 暂定验收阈值（Phase 1 结束时以实测冻结）

- 粒子数闭合与电子能量闭合相对误差 `< 1e-8`（增广诊断状态）；
- 稳态与长时瞬态偏差 `< 1e-5`；默认求解器对紧参考偏差 `< 1e-4`；
- 覆盖率/密度/温度非负、有限；`PlasmaState` 契约测试全部通过；
- Maxwell 速率系数积分与所选参考表/解析极限在声明适用域内一致（具体容差在 W1 记录）；
- 至少 3 个来源可追溯的 Ar 参考工况或明确标记的 synthetic 基准，给出 ne、Te、电离率、壁面损失占比与有限域说明；
- 不宣称真实设备定量验证。

**闸门 G1**：上述证据齐备且 `docs/validation.md` 有实际命令/数值/未闭合项，方可进入 Phase 2。

---
---

## Phase 3：双区 HiPIMS IRM 与周期波形（已完成，合成基准范围）

**定位**：在 Phase 2 Ar–金属模型基础上加入双区 0D 还原 IRM（IR 电离区 + bulk 体区）、周期 V(t)/I(t) 波形、显式二次电子鞘层加热通道、气体稀薄化与自溅射有效闭合、周期稳态求解与时间分辨双区 PlasmaState 导出；不含空间/PIC/磁控几何、第一性原理气体加热、反应溅射（Phase 4）与金属 CR/光谱（另立任务）。

### 交付清单

- [x] **P3-1 模型核心**：`discharge/irm.py`：`HipimsWaveform` 周期波形与梯形脉冲构造；`IrmParameters`；10 态双区模型（每区 5 态）；局域准中性；体积加权守恒 IR↔bulk 输运与电子能量交换；靶/壁损失；金属电离；SEE/其他加热拆分；稀薄化与自溅射有效闭合；速率缓存表与冷极限；逐点/全局守恒诊断；`IrmDiagnostics`。
- [x] **P3-2 周期求解**：`discharge/irm_solver.py`：逐周期 BDF 对数状态 + 7 累计诊断态；收敛判据（状态变化、闭合、脉冲能量不平衡）；更紧 `rtol` 重算 201 点完整周期；独立 4001 点稠密网格能量汇总；`HipimsPeriodicSolution` 周期摘要/诊断表。
- [x] **P3-3 导出与 CLI**：`export.py::hipims_periodic_to_plasma_state`（IR/bulk 双区、`Ar/Ar+/M/M+`、`eedf=None`、两区加热功率之和=`P_abs`、provenance/applicability）；CLI `hipims-periodic`（波形/几何/闭合/求解器参数、`--periods-csv-out`、`--state-out`）。
- [x] **P3-4 验证**：`scripts/run_phase3_validation.py`（8/8 PASS）、`results/phase3_report.md`、`phase3_validation_summary.json`、3 图、12 表、时间分辨双区导出状态、6 域 + 8 排除有限域表；低/基准/高功率趋势矩阵与文献量级/趋势核对（定性/量级，合成模型，非真实验证；显式标注余辉低 Te 合成外推）。
- [x] **P3-5 文档与治理**：`docs/irm_model.md`、`docs/validation_phase3.md`、ADR-0005、路线图/AGENTS/README/架构/契约/导出/来源/验证文档更新、CI 与仓库治理测试扩展。

### 暂定验收阈值（Phase 3 冻结）

- 周期收敛：最终周期最大对数状态变化 ≤ `1e-4`；累计电子/Ar/金属/能量闭合 ≤ `1e-5`；脉冲能量不平衡 ≤ `1e-5`；
- 波形/电学拆分：`P_ion_target+P_see_sheath=P_elec+P_plasma_pot`（`P_plasma_pot=V_p I`）、`P_abs=P_see_heat+P_other_heat≤P_elec`、`I=eA_t(1+γ)Γ_t` 相对误差 `<1e-12`；`η_see=η_other=η_abs, V_p=0` 退化为 `η_abs|V|I`；
- 双区导出：`PlasmaState v0.1` 往返校验通过，IR/bulk 两区、`eedf=None`、两区准中性与吸收功率之和闭合 `<1e-9`；
- 物理签名（合成基准）：IR 氩耗损、自溅射份额、SEE 加热份额为正且有界；IR 金属离子份额高于合成 DCMS Al 参考的 1.5 倍；峰值 Te 在合成 [1,5] eV 标记内；
- 趋势/文献：低/基准/高功率三工况全部收敛且峰值 ne、IR 耗损、有效产额、脉冲电学/吸收/SEE 能量单调增加；宽泛文献量级/趋势核对无矛盾，不宣称真实装置验证；
- 有限域登记完成；余辉低 Te 外推、真实数据/波形、空间/PIC、反应溅射、金属 CR、任意波形等显式排除。

**G3 状态**：`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`（2026-12-30，脚本 8/8）；开放项：真实 HiPIMS 波形/材料数据、真实装置验证、有效闭合标定、余辉低 Te 外推、逐时间/逐区 EEDF 存储（需升 schema + ADR/迁移）。Phase 4 已在用户确认后完成（见下方 Phase 4 部分），Phase 5 已完成（见下方 Phase 5 部分），主线规划收口。
---

## Phase 4：Ar–N₂–Al 反应溅射与 Berg 表面耦合（已完成，合成基准范围）

**定位**：将 legacy PVDStateLab Berg 反应溅射模块迁入 `surface/`，默认合成 Ar–N₂–Al (AlN, z=1)，用 `PlasmaState` 提供靶离子通量/离子能量/气体稀薄化并接收表面反馈；保留 legacy O₂ 守恒/折叠/扫描/反演回归；不解析详细 N/N₂ 等离子体化学、N₂ CR/光谱、空间表面动力学或脉冲分辨表面耦合。

### 交付清单

- [x] **P4-1 迁移核心**：`surface/parameters.py`、`berg.py`、`protocols.py`、`solver.py`：三态 Berg ODE/解析 Jacobian/派生通量/六态累计守恒预算/模式分类；稳态分支、折叠、全部根、解析稳定性；阶梯/斜坡协议、动态积分、双向扫描与跃迁分析、稳态一致性；N₂/AlN 合成案例与 legacy O₂ 回归案例。
- [x] **P4-2 反演迁移**：`surface/inference.py`：合成观测（与 legacy 同噪声/RNG 次序）、有界 NLS、轮廓似然、留出验证、OES-only 不可辨识基准；`inference.least_squares_identifiability` 增加可选 `relative_rank_tolerance`（默认不变）。
- [x] **P4-3 双向耦合**：`surface/coupling.py`：PlasmaState 边界提取（通量由电流/电压+靶闭合重建；能量；IR/bulk Ar 稀薄化；通量加权有效聚合/显式覆盖/缺信息报错）；有效 Berg 参数（离子通量、能量产额缩放、稀薄化）；表面反馈（金属产额因子、SEE 因子）；Phase 2 放电 ↔ Berg 稳态迭代耦合、守恒与 provenance；Phase 3 状态表面响应。
- [x] **P4-4 CLI/验证**：CLI `berg-branch`/`berg-coupled`；`scripts/run_phase4_validation.py`（8/8 PASS，约 9 s）、`results/phase4_report.md`、`phase4_validation_summary.json`、legacy 金标准、3 图、表、耦合状态、6 域 + 8 排除有限域表。
- [x] **P4-5 文档治理**：`docs/berg_surface.md`、`docs/validation_phase4.md`、ADR-0006、README/AGENTS/路线图/架构/契约/来源/验证文档、CI 与仓库治理测试。

### 暂定验收阈值（Phase 4 冻结）

- Legacy 回归：折叠/根/扫描与金标准一致（折叠 rel `<1e-9`，根 θ `<1e-8`，动态 `<1e-6`，守恒 `<1e-10`，扫描 `<1e-6 sccm`）；反演估计与 legacy 相对差 `<1e-4`；留出验证 RMSE/σ 与 legacy 差 `<1e-3`；OES-only 实用秩 1、不可辨识、轮廓区间无界。
- N₂/AlN：合成案例存在迟滞窗口；Q=0.80 sccm 三根稳定结构 `[T,F,T]`；气量/靶 N 原子/释放当量平衡 `<1e-12`；抽速增大窗口收窄。
- 双向耦合：迭代收敛（残余 `<=1e-5`），反馈因子产生非平凡变化；等离子体与 Berg 缩放闭合 `<1e-12`；稳态残差 `<1e-8`；耦合 `PlasmaState` 契约通过、provenance/applicability 完整；Phase 2 单区与 Phase 3 双区边界提取均成功（Phase 3 有效稀薄化 <1、有效能量通量加权）。
- 有限域登记完成；真实数据/装置、详细 N₂ 化学/CR、空间/亚表面动力学、脉冲分辨表面耦合等显式排除。

**G4 状态**：`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`（2026-12-30，脚本 8/8）；开放项：真实 Al–N₂/AlN 表面参数与真实装置验证、详细 N/N₂ 化学与 CR/光谱、空间/亚表面表面动力学、脉冲分辨表面耦合、`PlasmaState` 无 N/N₂ 字段（schema 不变，ADR-0006）。Phase 5 已在用户确认后完成（见下方 Phase 5 部分）。
---

## Phase 5：模式 C 合成多观测同化、UQ、受限域代理与工艺窗口（已完成，合成基准范围）

**定位**：在 Phase 2–4 基础上实现模式 C 多观测数据同化（电学 + OES 代理 + 其他观测）、UQ/可辨识性报告、合成真值恢复与留出工况验证、先基线后受限域代理模型及误差-加速比证据、Mode C PlasmaState 导出与仿真层工艺窗口优化；不训练“工艺→Te/ne”端到端黑箱，不接真实设备闭环；不使用真实实验/OES 标定数据。

### 交付清单

- [x] **P5-1 观测与融合**：`inference/assimilation.py`：`ModeCObservationModel`（`electrical_current_A`、`oes_ar_au`、`metal_absorption_density_m3`；未知 `[eta_abs, wall_loss_area_scale, sputter_yield_ref_scale]`；参考工况与 6 留出 DC 工况）；渐进融合可辨识性（秩 1/3→2/3→3/3、条件数 5.19）；3 独立重复训练（9 残差）与留出验证（18 残差）。
- [x] **P5-2 代理与物理精修**：`inference/surrogate.py`：受限参数盒 3D Chebyshev 响应面（27 物理节点、log 输出、域外抛错/回退）；独立内点最大误差 0.42%；前向加速 ~1.4×10³×（最近实测 ~1379×，随计时波动）；`surrogate_assisted_fit` 代理 NLS 搜索 + 代理 Jacobian/物理残差 Gauss–Newton 精修 + 物理有限差分协方差；仅拟合加速约 3.9–4.1×（含训练约 1.1–1.2×，摊销拐点 ~1.5 次），最终与物理基线参数差 2.8e-8。
- [x] **P5-3 同化/UQ/剖面**：合成噪声训练真值恢复（最大相对误差 0.89%、max |z|=0.25、reduced χ²=0.559）；留出工况 RMSE/σ=1.137；参数/输出协方差、MC vs 线性比值 0.965–1.031；电学单源剖面平坦无界（max Δχ²=1.1e-16）vs 全融合 η 95% 剖面有界 [0.6571,0.7214] 含真值。
- [x] **P5-4 导出与优化**：`export.py` 支持 mode C（`EXPORT_MODES=("A","B","C")`、`mode_C_assimilated_absorbed_power`）；`export_mode_c_state` 传播 ne/Te/Al/Al+ 不确定度与完整 provenance（schema 0.1.0 不变，ADR-0007）；`inference/process_optimization.py` 仿真层 N₂ 工艺窗口优化（最优 Q=0.9463 sccm、θ_t=0.464、化合物通量 +54.9%）。
- [x] **P5-5 验证与治理**：`scripts/run_phase5_validation.py`（9/9 PASS，约 30 s）、`results/phase5_report.md`、`phase5_validation_summary.json`、3 图、表、Mode C 状态、6 域+8 排除有限域登记；`docs/data_assimilation.md`、`docs/validation_phase5.md`、ADR-0007、治理/架构/契约/来源/验证/README/路线图与 CI/仓库测试更新。

### 验收阈值（Phase 5 冻结）

- 合成真值恢复：满秩/可辨识、reduced χ² 合理、参数真值误差 <5%、|z|<3；与物理基线参数一致 <1e-4。
- 留出验证：未见 DC 工况总体 RMSE/σ∈[0.5,1.5]、分工况 <2.0；留出数据不参与拟合。
- UQ/不可辨识：参数/输出真值区间覆盖；MC/线性比值∈[0.75,1.25]；秩亏子集 std NaN/cond inf/剖面平坦无界；全融合剖面有界含真值；不输出伪唯一解。
- 代理：独立内点最大相对误差 <1%、均值 <0.5%；前向加速 >100×；仅拟合加速 >2×；最终物理精修/校验；域外抛错/回退物理；明确非端到端黑箱。
- 导出：Mode C `PlasmaState v0.1` 校验往返、不确定度/来源/适用域完整、schema 不变。
- 工艺优化：稳定可行解、组成/覆盖约束满足、目标改善且明确 simulation-only 无真实设备/闭环。
- 有限域登记完成；真实数据/OES 标定/设备、黑箱代理、全局/多目标优化、脉冲/反应溅射同化、金属 CR/ArSpecTwin 等显式排除。

**Phase 5 状态**：`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`（2026-12-30，脚本 9/9）；开放项：真实 OES 标定/实验数据/装置验证/闭环、脉冲与反应溅射模式 C 同化、更广域/多保真代理、多目标鲁棒优化、`PlasmaState` 新字段（需升版 + ADR）、金属 CR/光谱与 ArSpecTwin 协作。**Phase 0–5 主线规划收口；无下一阶段自动启动。**
---
## Phase 6：物理可信度与软件可用性收敛（已完成，数值/软件范围；物理验证 BLOCKED）

**定位**：不堆叠新模型，将现有软件从合成科研原型推进为具备可追溯来源、可信闭合审查与统一科研工作流的工具；不伪造来源/文献/许可，不把合成基准宣传为真实物理验证，不引入 PIC-MCC/复杂 N₂/金属 CR，不修改 ArSpecTwin。

### 交付清单

- [x] **W6.1 真实物理数据资产与来源管理**：27 项需求登记（available/acquirable/needs_theory/missing）；六类 `source_class`（synthetic/evaluated/literature/theoretical/experimental/calibrated）+ `unclassified_external` fallback；保守混合可信度（任一合成即 `synthetic_benchmark`/`mixed_synthetic_external_sources`）；`MetalTarget`/`RateDataset` 来源/许可/哈希字段；`load_target_manifest` 与 CLI/配置/工作台显式选择外部速率/靶参数；受限数据本地闸门；公开仓库仍仅合成资产。
- [x] **W6.2 物理模型闭合审查**：`docs/phase6_audit.md`；`model_capabilities_v0.1.json`/`capabilities.py` 机器可读能力/适用域/验证声明；`discharge/consistency.py`（Mode B 输入电流/靶通量/SEE/功率、Bohm 诊断比、IRM 功率拆分/周期闭合/余辉外推标志、电压/等离子体势符号约定、无重复能量计数）；未改动物理方程范围。
- [x] **W6.3 工况输入与独立验证**：`DeviceConfig`/`ConditionConfig` v0.1.0 + `run_condition_config` + run record（配置/设备/状态 SHA256）；CSV 波形导入（s/ms/us/ns、电压/电流极性、周期、端点 require/average、异常值 error/clip、线性插值/重采样、SHA256 元数据）；数值 vs 物理验证体制分离；`ar_al_dcms_literature_v0.1` 物理基准 **BLOCKED**（4 条阻塞理由，拒绝合成替代）。
- [x] **W6.4 统一科研工作台**：`app/unified_workbench.py` + 路由保留 Phase 1 兼容页；纯 Ar、DCMS、HiPIMS（梯形/CSV）、Berg（分支/耦合）、时间/物种演化、合成反演/UQ、数据来源/适用域、导出/回读/ArSpec 请求下载；全部调用后端，无前端物理公式；AppTest 通过。
- [x] **W6.5 ArSpecTwin 联通准备**：`arspec_cr_request v0.1.0` 独立文件适配器 + `docs/interop/` 规范与样例；Ar 基态/Ar⁺/总 Ar 映射，`Ar*` 仅作有效池且明确非光谱能级，时间/分区逐记录不静默平均，EEDF/单位/不确定度传播边界，`spectral_forward.included=false`；无运行期依赖。
- [x] **W6.6 工程收口**：软件版本 0.2.0；README/AGENTS/architecture/data_provenance/validation/plasma_state_contract/export_and_ui 同步；CI Python 3.11/3.12/3.13 矩阵 + ruff + compileall + wheel build + Phase 6 CLI smoke；`scripts/run_phase6_validation.py` 9/9、`results/phase6_report.md`、`phase6_validation_summary.json`、`results/phase6/`；ADR-0008；`docs/license_review.md` 仅建议不添加 LICENSE。

**Phase 6 状态**：`PASS_FOR_NUMERICAL_AND_SOFTWARE_SCOPE_PHYSICAL_VALIDATION_BLOCKED`；阻塞项：独立许可文献/装置基准、真实材料/表面/诊断数据、Mode B Bohm 电流非强制自洽/余辉外推/无逐时分区 EEDF 等闭合限制、许可证决定；Phase 7 需用户确认后另立。

## Phase 2–5 摘要

- **Phase 2（Ar–Al/Cu DCMS，模式 B，已完成，合成基准范围）**：见上方交付清单与 [docs/validation_phase2.md](validation_phase2.md)；金属光谱另立任务。
- **Phase 3（HiPIMS IRM，已完成，合成基准范围）**：见上方交付清单与 [docs/validation_phase3.md](validation_phase3.md)；参考 Raadu et al. 2011 与 Gudmundsson 2020 作为背景/量级核对，不作标定。
- **Phase 4（Ar–N₂–Al 反应溅射，已完成，合成基准范围）**：见上方交付清单与 [docs/validation_phase4.md](validation_phase4.md)；legacy O₂ 回归与合成 N₂/AlN 边界已交付。
- **Phase 5（模式 C 与代理/工艺窗口，已完成，合成基准范围）**：见上方交付清单与 [docs/validation_phase5.md](validation_phase5.md)；模式 C 合成多观测同化、UQ/不可辨识报告、受限域 Chebyshev 代理 + 物理精修、Mode C 导出与仿真层工艺优化；未使用真实数据/设备/闭环，无端到端黑箱。

---
## Phase 7：物理数据与独立基准（已完成，模块级真实数据/模型基准；器件级验证 BLOCKED）

**定位**：在 Phase 6 架构上集中完成真实物理数据接入、独立基准验证与 PVD 工况可信计算闭环；不新增 PIC-MCC/复杂 CR/ML，不修改 ArSpecTwin，不提交受限 raw 数据。

### 交付清单

- [x] **Task 0 收口修复**：`origin/source_class` 一致性校验；波形与有效闭合参数可信度组件；非零 Vp 与 ±V 极性/IRM 电学测试；CLI/config/UI/导出来源一致。
- [x] **Task 1 物理数据**：本地受限真实数据 5 个（NIFS/IEEJ、LXCat Puech、NIFS ALADDIN Ar I/II、Al/Cu I）；公开 CC BY 4.0 文献靶拟合；27 项处理状态（acquired=9/source_found=2/theory=6/missing=10）。
- [x] **Task 2 独立基准**：速率积分独立对比（最大 3.47%，Te≥2 <1%）；纯 Ar 独立解 Te/ne 差 <0.1%；Ar–Al/Cu DCMS 真实数据基准；HiPIMS 真实数据+Gudmundsson 2020 开放范围；独立 Berg 求解器（差 3e-11）。
- [x] **Task 3 HiPIMS**：真实数据有效域占比 1.000（合成 0.195）；多功率/气压/脉宽与 ±15% 闭合敏感性；初始态差 4e-5；DCMS/IRM Bohm 诊断分布。
- [x] **Task 4 ArSpec 闭环**：真实状态 `arspec_cr_request v0.1` 样例与物理语义核对。
- [x] **验证**：`scripts/run_phase7_validation.py` 11/11；`docs/phase7_data_and_benchmarks.md`、`docs/validation_phase7.md`、ADR-0009。

**Phase 7 状态**：`PASS_FOR_NUMERICAL_AND_INDEPENDENT_MODULE_BENCHMARK_SCOPE_DEVICE_VALIDATION_BLOCKED`；器件级物理验证/许可表面数据/真实波形仍 BLOCKED。**无下一阶段自动启动。**

## 明确不做

- 不在任何阶段引入 ArSpecTwin 运行期依赖或修改其代码（跨项目协作另立任务，仅版本化文件）；
- 不把金属 CR/光谱、N₂ 详细 CR、空间流体/PIC、真实实验/OES 标定/装置验证/闭环、端到端黑箱代理混入当前主线；Phase 0–6 已在数值/软件/合成基准范围交付（物理验证 BLOCKED），后续扩展需用户确认；
- 不引入数据库、微服务、FastAPI/React 平台；界面保持轻量；
- 不伪造材料常数、不把合成/文献结果说成真实实验验证；
- 不在用户未确认时自动启动新阶段、真实数据接入或设备闭环；当前 Phase 0–7 交付已完成，器件级物理验证与后续扩展需另行确认。

---

## Phase 8：物理数据补全与文献工况代理基准（已完成，模块/代理范围；器件级验证 BLOCKED）

**定位**：修复 P0 电势/功率一致性与统计语义；接入本地 OPEN-ADAS ADF04 Al/Cu 激发到电子能量方程；新增 CC BY 4.0 实验 Cu SEE 锚点；建立显式假设的 Al/Cu HiPIMS 文献工况代理基准；不修改 ArSpecTwin、不提交受限 raw、不声称器件级验证。

### 交付清单

- [x] **P0 一致性**：对地参考 `E_i=V_plasma−V_target`（−350 V 靶/+20 V 等离子体→370 eV）；IRM `P_ion+P_see=P_elec+V_plasma*I`；拒绝正靶偏压与负 Vp；统计字段 `max_over_min_ratio` 与 `spread_relative` 分开（1.37–2.49 vs 149%）。
- [x] **ADF04 激发**：`RateProcess.rate_model="maxwellian_table"` 直接 Maxwell 速率/能量损失表；OPEN-ADAS Al I/Cu I 本地解析；`ar_metal_{al,cu}_real_20261231` 组合数据集；Al/Cu 激发在 DCMS 能量方程生效，Al IRM 收敛；Cu IRM 含激发未收敛登记为限制。
- [x] **实验 SEE**：CC BY 4.0 Cu SEE 锚点 manifest（Buschhaus 2022：0.04<300 eV、0.07@800 eV）与 DCMS 接入；Al SEE（Marcak 2015 闭源）保持阻塞。
- [x] **文献基准**：`ar_al_cu_literature_hipims_benchmarks_v0.1.json`（Raadu 2011 Al、Gudmundsson 2022 Cu 代理；摘要条件/假设分离；非完整波形复现）。
- [x] **验证**：`scripts/run_phase8_validation.py` 6/6（本地模式）；`docs/phase8_physics_data_and_closure.md`、`docs/validation_phase8.md`、ADR-0010。

**Phase 8 状态**：`PASS_FOR_PHASE8_MODULE_DATA_AND_LITERATURE_PROXY_SCOPE_DEVICE_VALIDATION_BLOCKED`；器件级验证、Al SEE、Ar* 速率、完整真实波形仍 BLOCKED。

---

## Phase 9：物理可信度收敛与 Cu-HiPIMS 诊断（已完成，模块/诊断范围；Cu 周期解未闭合、器件级验证 BLOCKED）

- [x] **P0 功率闭合**：外部电源 `P_elec` 与等离子体势内部交换分离；低电压 `P_abs≤P_elec`；`V_p=0` 精确退化。
- [x] **能量损失基准**：Al/Cu ε_c(Te) 独立重算；Cu ADF04 缺低能亚稳态/弹性通道明确记录；Cu 电子密度剧烈下降解释为强冷却敏感性而非调参修复。
- [x] **Cu-HiPIMS 诊断**：实际周期求解（3 初值、Radau/LSODA、实验 SEE/文献 SEE 两套激发缩放延拓）完整记录失败/未收敛；移除硬编码收敛标志；修复速率表缓存键。
- [x] **数据补全**：BEB Ar* 理论逐级电离公开数据集（猝灭仍缺）；本地 Marcak Al SEE 数字化；SEE 自离子假设显式标记；统一 `current_status`/`status_history`。
- [x] **验证**：`scripts/run_phase9_validation.py` 8/8；`docs/phase9_physics_credibility_convergence.md`、`docs/validation_phase9.md`、ADR-0011。

**Phase 9 状态**：`PASS_FOR_PHASE9_MODULE_CREDIBILITY_AND_DIAGNOSTIC_SCOPE_DEVICE_VALIDATION_BLOCKED`；器件级验证、Cu-HiPIMS 新数据周期闭合、文献完整几何/波形、自离子 SEE、Ar* 猝灭仍阻塞。

---

## Phase 10：自洽放电闭合、Cu 约化反应网络、功率沉积与文献工况（已完成，模块/文献条件范围；器件级验证 BLOCKED）

- [x] **电流闭合**：`current_closure="imposed"`（默认回归）| `"bohm_limited"`（`I_eff=min(I_input, I_Bohm)`，逐时刻/汇总记录 current-limited/维持比，非物理/熄灭显式标记）。
- [x] **Cu 约化碰撞网络**：本地摄取 Gudmundsson 2022 Table 1 低激发（2D5/2 1.39 eV、2D3/2 1.64 eV、2P 3.79/3.81 eV）、Freund 测量拟合基态电离（R20）、逐级电离通道（R21–R23）与 Bogaerts 1998 能级方案；Eq.(3) 与 Table 1 R10/R11 在 Te≥2 eV 差 <0.5%；ε_c(3 eV) 由 ADF04 175.8 eV 降至 33.6 eV；弹性通道/原始 Freund/Zatsarinny/Shorifuddoza 获取受阻显式记录。
- [x] **两通道功率沉积**：`power_deposition_model="simplified"`（默认）| `"two_channel"`（高能二次电子回捕/IR-bulk 路由与体热电子通道分离），恒等式保持；参数未标定、做敏感性对照。
- [x] **求解稳定性**：电子密度/Te 事件检测、失败前状态快照（异常属性 + JSON）、真实参数连续延拓 `solve_periodic_hipims_continuation`。
- [x] **文献工况对照**：`ar_al_cu_literature_hipims_benchmarks_v0.3.json` + 本地数字化波形；Raadu 2011 Al 脉冲相偏高 ≥2×（不匹配，如实记录）；Gudmundsson 2022 Cu Case I 单脉冲相简化 η_other=0.1 bohm_limited 落在文献范围，Cu+ SEE≈0 显式对照；全 560 Hz 周期 bohm_limited 解为电流饥饿/低 Te 非维持状态，显式标记。
- [x] **数据管理**：Ar* 需求拆分为 `DATA-AR-STEPWISE-IONIZATION`（theoretical_supplemented）与 `DATA-AR-QUENCHING`（no_reliable_data），共 28 项；Phase 7 acquired=9 保持；新增公开 v0.3 文献 manifest 与本地源/受阻源记录。
- [x] **验证**：`scripts/run_phase10_validation.py` 初版 7/7；经 Phase 11.1 v0.4 严格同时间协议复核后为 5/7 PASS（`P10-LIT-AL-01`、`P10-LIT-CU-01` 改判 FAIL/NOT_MATCHED，其余 5 项 PASS）；`docs/phase10_self_consistent_closure_and_cu_network.md`、`docs/validation_phase10.md`、ADR-0012。

**Phase 10 状态（经 Phase 11.1 严格复核修订）**：`FAIL`（原 `PASS_FOR_PHASE10_SELF_CONSISTENT_CLOSURE_AND_LITERATURE_CONDITION_SCOPE_DEVICE_VALIDATION_BLOCKED` 中两项文献 PASS 已被 v0.4 同时间协议改判为 FAIL/NOT_MATCHED；模块/数值/数据检查 5 项保持 PASS）；器件级验证、全周期自洽维持 Cu/Al 放电、Cu 弹性动量转移、原始 Freund/Zatsarinny 数据、Ar* 猝灭仍阻塞。

---

## Phase 11：HiPIMS 放电维持机制与完整周期物理闭合（已完成，可信度整改/余辉/离线碰撞网络审计/严格文献协议/接口闭合；器件级验证 BLOCKED）

- [x] **11.1 可信度整改**：Cu 约化网络有效域修正为发表 Te=1–7 eV（0.05–15 eV 仅数值网格；与 Ar 交集 1–5 eV）；维持判据统一为 `min(I_Bohm_supply/I_input)>=1`，imposed 供流不足显式标记且不判维持；SEE 采样索引对齐；v0.4 严格同时间文献协议（无仅完成即 PASS）；Phase 10 文献 2 项改判 FAIL/NOT_MATCHED。
- [x] **11.2 余辉与重燃**：周期轨迹关断期 Te/ne 衰减、密度保留、重燃时间/密度恢复、积分电离源/电子损失/壁损失/靶损失粒子预算；定量解释 560 Hz Case I 不能维持（供流峰值 4.63 A vs 输入 20.59 A、活性最小维持比 0.184、余辉 97.8%、残留 Te 0.014 eV、余辉有效比例 0）；0.15× 模型范围主电流相位可信但全周期不可信，未调密度下限/加热系数。
- [x] **11.3 碰撞网络补齐与审计**：离线单向周期 Cu(2D5,2D3,2P) 动态亚稳态 ODE（Table 1 冷电子拟合、无弹性、不反耦合 10 态 IRM）；碰撞网络审计显式分离 IRM 已含/离线诊断/缺失通道（Cu 弹性、Cu 重粒子耦合、Al 弹性/电荷交换/亚稳态、Ar* 猝灭），不伪造速率。
- [x] **11.4 严格文献基准**：v0.4 同时间比较 Al @ 50 µs 与 Cu @ 40 µs（单脉冲+周期）均 NOT_MATCHED，失败观测量与数值写入 `results/phase11/tables/`，不调参掩盖。
- [x] **11.5 软件闭合**：CLI/DeviceConfig/Workbench 同步闭合与功率沉积模式；PlasmaState 导出与 ArSpec CR 请求传播 `discharge_credibility`/`status_flags`/`credible_for_*`/`device_validation_eligible=False`；不引入 ArSpecTwin 运行时依赖。
- [x] **验证**：`scripts/run_phase11_validation.py --require-local-data`（gate `PARTIAL_PASS_LITERATURE_NOT_MATCHED`，9 PASS/2 NOT_MATCHED，文献未匹配时退出码 1）与 `--interface-only`（`INTERFACE_ONLY_PASS`）；`docs/phase11_hipims_maintenance_credibility_closure.md`、`docs/validation_phase11.md`、ADR-0013。

**Phase 11 状态**：`PARTIAL_PASS_LITERATURE_NOT_MATCHED`（核心 11.1/11.2/11.3/11.5 与协议完整性 PASS；严格同时间文献 Al/Cu NOT_MATCHED；器件级验证 BLOCKED）。后续阻塞：10 态 IRM 反耦合 Cu 亚稳态与 Cu 弹性、Al 完整碰撞/冷却与 Ar* 猝灭、后辉电子加热/磁约束/双电子群映射、文献数字化波形与未标定加热参数。

---

## Phase 12：可用磁控溅射物理模型收敛（已完成核心 WP；显式低温截面扩展模型范围建立全周期可信算例，严格 published-fit 未建立；器件级验证 BLOCKED）

基线：37c42b4（PR #6）。分支：`feat/phase12-usable-magnetron-model-convergence`。

- **WP0 审查整改**：`cu_kinetics.py` 保守 Cu(2S,2D5,2D3,2P,Cu+) 分数动力学（sum=1、基态动态）、电子能损功率 W/m³ 单位修正、v0.5 manifest + `literature_validation.py` 派生 Cu+/Ar+ 计分与非法样本拒绝；v0.4/Phase10–11 历史证据保留。
- **WP1 碰撞网络**：公开 `collision_models.py` 理论屏蔽库仑 Born Cu/Al 弹性（source_class=theoretical，非 evaluated）；Fig.1 基态 Maxwellian ε_c 审计（1/2/3/5 eV 残差 −11.9%/−25.1%/−30.0%/−32.8%，不拟合）；ALADDIN 截面积分低温审计；碰撞审计区分理论/离线/缺失通道（Cu 高激发态、Shorifuddoza 弹性、Ar* 猝灭、Al 分辨通道仍阻塞）。
- **WP2 闭合**：通量加权 `n_i u_b` 物种靶损失/溅射/SEE；`current_closure="predicted"` 接口与单态恒等式（无外电路自由运行不稳定作为局限报告）；IRM `metal_level_model="resolved_cu"`（14 态，2D5/2D3 动态，2P QSS，Ar+ CT，避免激发能重复计入）；理论金属弹性能损可选；余辉能量/气体稀化预算诊断。
- **WP3 文献/周期**：S0 单区混合极限→S1 两区→S2 分辨能级同时间对照；v0.5 Al/Cu 严格同时间均 NOT_MATCHED（Cu 派生比值 370.8 失败）；真实 Cu Case I 560 Hz bohm_limited 23 周期收敛但供流受限（峰值供给 4.61 A vs 输入 20.59 A）、余辉 Te 0.0128 eV、全周期可信 false；published-fit 0.15× resolved_cu 27 周期收敛，主相位可信 true、全周期 false（余辉有效比例 0.00281、min Te 0.01292 eV）；显式低温截面扩展（`cross_section_extension`，floor 0.01 eV）0.15× resolved 29 周期收敛，peak Te 3.953 eV、min Te 0.01644 eV、peak 2D5/2D3=5.828e18/3.121e18 m⁻³，`credible_for_full_period_analysis=True` 但 `credible_for_full_period_published_fit_scope=False`；显式模型范围全周期可信目标达成，严格 published-fit 目标仍未建立。
- **WP4–WP5**：纯 Ar / Ar–Al DCMS / Ar–Cu HiPIMS 三案例 PlasmaState、ArSpec CR 请求、示例图与摘要表；ArSpecTwin 探测无 `arspec_cr_request` reader 且公共 CLI 无固定各价态布居约束 → 消费端 BLOCKED（未修改 ArSpecTwin、未强制封闭 CR 重求价态）；BDF 5e-6/1e-6/1e-7 三容差/输出网格周期收敛与守恒；证据哈希 `results/phase12/tables/evidence_hashes.csv`。

**Phase 12 状态**：Gate `PARTIAL_PASS_LITERATURE_NOT_MATCHED`；core checks PASS、文献 NOT_MATCHED、显式低温截面扩展模型范围全周期可信算例 ESTABLISHED（published-fit scope 仍 false）、ArSpecTwin 消费端 BLOCKED、器件级验证 BLOCKED。

---

## Phase 13：Ar–Al/Cu 多物理放电闭合与光谱计算链路建设（核心 WP 完成；真实 Case I resolved 与消费端/在线动力学阻塞；器件级验证 BLOCKED）

基线：PR #7 b23f507；分支 `feat/phase13-multiphysics-closure-and-oes-chain`。

- **WP0**：修复 PlasmaState Cu=基态 2S 契约、同时间评分实际时间校验、Phase12/13 证据相对路径、有效电流/功率导出口径、三级碰撞审计与 legacy stepwise 误标、CI 纳入 Phase11–13 接口检查。
- **WP1**：新增真正 5 态 `SingleZoneIrmModel`（Al Raadu @50us 单区 8.33eV/3.16e19/0.275/0.930 vs 双区 5.24eV/7.81e18/0.342/0.405；Cu CaseI @40us 2.19eV/2.85e19/0.998/0.999 vs 双区 1.82eV/9.30e18/0.989/0.996）；新增 `control_mode=voltage` + `circuit_model=series_resistance`，Cu Case I R_s=20Ω 23 周期，预测峰值 9.30A vs 参考 20.59A，E_supply 0.14425J = E_delivered 0.10722J + E_resistor 0.03702J（误差 6.3e-9），closure 4.7e-6；真实 Case I resolved 全周期第 3 周期非有限，如实记录 BLOCKED。
- **WP2**：Cu Ar 稀化消融 rc=0→0.003、0.1→0.111、0.25→0.252、0.5→0.442、1→0.692、2→0.908、5→0.996、10→0.999；gas exchange 消融记录；定量归因有效稀化耦合支配，未标定/拟合文献耗尽系数。
- **WP3**：三级通道审计完成；Ar* 动态池/在线 Penning、Cu 高激发态、Al 分辨能级、高能电子群仍阻塞。
- **WP4**：162 组 Al/Cu 单脉冲参数扫描（压力/电压/脉宽/周期频率 duty/target），120 完成/42 数值失败；完成样本均非维持（0 组全程维持，点火建立阶段供给不足），数值失败独立为未知；相图与敏感性排序输出。
- **WP5**：三案例 PlasmaState + ArSpec 请求；Ar–Cu 受限波形派生态仅本地 `data_local/phase13/`；ArSpecTwin 消费端无 reader/固定各价态布居约束，BLOCKED（未修改对方仓库）。

**Phase 13 状态**：Gate `PARTIAL_PASS_ARSPEC_CONSUMER_AND_RESOLVED_CASE1_BLOCKED_WP3_GAPS`；WP0/单区/电路/稀化消融/扫描/状态请求/路径检查通过；真实 Case I resolved 全周期与 ArSpecTwin 消费端及 WP3 在线通道阻塞；器件级验证 BLOCKED。

## Phase 14：放电物理闭合、有效工况域与跨仓库光谱联动（部分完成；真实全周期/有效域/消费端阻塞）

- **WP0**：合并 PR #6→#7→#8；电路 brentq/残差/合规极限；Penning 审计分离；数值失败独立未知；Workbench 外电路同步。
- **WP1**：真实 Case I resolved-Cu BDF/Radau 分量级失败证据（`ir_cu_2d5_density_m3=inf` 等）；有界延拓 0.15→0.75× 收敛，1.0× 仍 BLOCKED。
- **WP2**：两区中性气体粒子/热能守恒候选闭合（显式未标定参数）。
- **WP3**：动态 Ar* 池 + 在线 Penning、冷热双群电子方程；Cu 高激发态/Al 分辨/evaluated Ar* 数据缺口 BLOCKED。
- **WP4**：24 组全周期尝试均在 15 周期预算内未收敛（all numerical_failure），可信工况图未建立（BLOCKED，未降低门禁）。
- **WP5**：只读 ArSpecTwin R4.11 得到 PVD 纯 Ar→Ar I/Ar II 理论谱（82655 线，节点 2.5 eV，本地全谱 data_local/phase14）；多物种固定电荷态消费端 BLOCKED；器件级 BLOCKED。

## Phase 15：综合放电物理、固定电荷态光谱闭环与自适应有效工况域（模型范围完成；多物种/evaluated 数据与器件验证阻塞）

基线：PR #9 d8316f0（Phase 14）；分支 `feat/phase15-integrated-physics-fixed-state`。

- **WP0/审查缺陷关闭**：固定电荷态输出逐物种精确保持输入 Ar I/Ar II 粒子数与电荷中性（ArIII=0），逐物种光谱验收（精确 `ArI`/`ArII` 物种标识与能级前缀，不再用“至少一种 Ar 物种”判定）；中性气体 IR↔bulk 交换按流向选取上游给体温度；点火失败/有效域外/周期熄灭分类优先级修正；WP4 自适应预算、热启动与 checkpoint 复用/失败诊断。
- **WP1**：真实 Cu Case I resolved-Cu low-Te 截面扩展模型范围连续延拓 0.15→0.35→0.55→0.75→0.95→1.0（34/33/20/20/23/17 周期），checkpoint schema `pvdplasmatwin_continuation_checkpoint 0.1.0`；目标严格求解 BDF `rtol=final_rtol=1e-8` 3 周期：最终状态变化 4.104e-5、最大闭合 6.823e-8、脉冲能量不平衡 2.876e-8，全周期粒子/能量守恒通过；peak Te=2.5776 eV、min Te=0.012544 eV、peak ne=7.810e19 m⁻³、peak 有效电流 20.586 A、Bohm 供给 39.147 A；`published_fit_scope=false`、严格 published-fit 全周期可信仍未建立；未降低 floor/加热系数。
- **WP2**：版本化固定电荷态纯 Ar 光谱闭环（`arspec_fixed_charge_state_spectrum 0.1.0`，只读 ArSpecTwin 本地资产消费脚本，不修改仓库/无运行期依赖）：输入 ArI 1.20716e20/ArII 3.84845e17 m⁻³，输出相对误差 2.71e-16/9.98e-16、ArIII=0、精确线数 7422/773、准中性相对误差 9.98e-16、`solver_acceptance` 全 True；完整谱仅本地 `data_local/phase15/arspec/`；金属/Ar* 多物种固定态仍 BLOCKED。
- **WP3**：主 IRM 可选中性气体（state_size 10→12，流向上游给体温度/能量残差 0）、动态 Ar*+在线逐级电离/Penning（源/淬灭/壁/逐级/Penning 显式）、双群电子（基态能量 RHS 相对差 0，不重复计数损失）；全部扩展开关默认关闭、不写入 `PlasmaState v0.1`（导出 applicability/provenance 记录 `phase15_integrated_coupling`）；evaluated Ar*/Cu 高激发态/Al 分辨数据缺口保持 BLOCKED。
- **WP4**：24 组 Al/Cu×p(0.5,1.0 Pa)×V(−450,−600 V)×I(2,5,10 A) 自适应扫描（预算 15/30/60 周期、最近数值收敛锚点热启动、WP4 checkpoint 持久化摘要/指标/周期数）；14 完成（7 `stable_maintained`、5 `out_of_validity_domain`、2 `periodic_extinction`）、10 显式 `numerical_failure`；物理有效可靠锚点 2 个（`Al_p0.5_V600_I2`/`Al_p0.5_V600_I5`），`numerically_reliable_anchors` 另含 Cu p0.5 V600 I2/I5（有效域外）；数值收敛/物理有效性/放电维持三轴分列。
- **WP5**：CLI/Workbench/能力清单同步耦合开关、continuation/checkpoint 参数与 Phase 15 结果；synthetic 与本地真实/文献数据分层；公开证据 `results/phase15/` 无本机绝对路径，完整受限谱/checkpoint 仅在 gitignored `data_local/phase15/`。

**Phase 15 状态**：Gate `PARTIAL_PASS_MODEL_SCOPE_WITH_EXPLICIT_BLOCKED_DATA_AND_MULTISPECIES_GAPS`（11 PASS / 0 FAIL / 2 BLOCKED）；WP1 真实工况延拓/全周期守恒、WP2 固定电荷态纯 Ar 光谱闭环、WP3 一体化可选耦合、WP4 自适应有效工况域、WP5 同步与证据卫生通过；金属/Ar* 多物种固定态、evaluated Ar*/Cu 高激发态/Al 分辨数据与器件级验证 BLOCKED；严格 published-fit 全周期可信仍未建立；详见 [validation_phase15.md](validation_phase15.md)。

---

## Phase 16B：PVD 光谱与工艺工作台（软件/协议范围完成；器件级验证 BLOCKED）

基线：main `3a0c5f0`；分支：`feat/phase16b-workbench`。

- **WP1 PlasmaState v0.2 加法契约**：`SCHEMA_VERSION=0.2.0`，新增可选 `gas_density_m3`、`gas_internal_energy_density_J_m3`、`electron_groups`、`species_totals_m3`、`level_populations_m3`；兼容加载/迁移 v0.1；动态气体状态导出逐时间/逐区动态温度/压力（不再导出固定值）并校验理想气体与单原子内能关系；`Ar*` 有效池禁止作为光谱能级；双群电子不重复计数（ADR-0018）。
- **WP2/WP3 固定电荷态光谱 v0.2 与混合背景**：`arspec_cr_request 0.2.0`（规范化 `request_content_sha256`、全部离子完整 `charge_ledger_m3`、非 Ar 背景离子保留、真实 `ne`、`metal_cr_included=false`）；响应 `arspec_fixed_charge_state_spectrum 0.2.0` 严格非有限数/请求身份/数据版本/非空且有界适用域/混合电荷账本（含逐离子电荷与电荷密度一致、规范准中性相对误差键）/约束与外部源汇精确别名校验，区分 `constraint_residuals`、`equilibrium_residuals` 与被替换平衡方程外部源汇 `S_ext=-Ap`；30/30 严格变异拒绝测试；有效 `Ar*` 绝不映射真实光谱能级；不修改 ArSpecTwin 仓库、无运行期依赖。
- **WP4 多时间点双区光谱流水线**：`spectral_pipeline.py` 支持 `contract_test`（显式非物理协议测试）/`precomputed`（请求身份+记录索引精确匹配）/`external_consumer`（独立只读子进程）；从 Phase 15 双区周期状态生成时间分辨、归一化区域加权空间谱、梯形脉冲积分与时间平均谱，写出请求/记录/4 个 CSV/`pipeline_result.json`；子区间/非完整周期显式 `complete_period=false`；`contract_test` 6 记录全部校验通过；本地真实周期状态经外部消费域内子集（索引 1–4）8 条记录通过、全周期因余辉低 Te 超声明域显式拒绝，完整产物仅存 `data_local/phase16b/`。
- **WP5 批量工况任务编排**：`batch.py` 定义 `pvdplasmatwin_batch_spec/status/cache_entry 0.1.0`；支持 `condition`/`spectral` 任务、依赖/环检测、模型/状态/后端兼容与前提检查、确定性缓存键与产物索引/SHA256 完整性校验、原子状态跟踪、有界重试、故障/依赖跳过分类与修复后恢复、选择性执行；示例规范 2 任务首次成功/二次全缓存，故障恢复场景通过。
- **WP6 六模块 Workbench 与 CLI**：Workbench 重组为 `设备与工况 / 物理求解 / 等离子体状态 / 工况空间 / 虚拟光谱 / 验证与数据`，全部调用真实后端（条件配置、四类物理求解、批量编排、光谱流水线、验证数据）；CLI 新增 `spectral-run`、`batch-validate`、`batch-run`、`batch-status` 并同步 `info`；CLI 与 UI 对相同状态/参数产生相同请求身份哈希与校验结果。
- **WP7 验证、示例与证据**：`scripts/run_phase16b_validation.py` 7 项检查（6 PASS + 1 `PASS_LOCAL_ONLY`，0 FAIL）；`examples/spectral/batch_example_v0.1.json`；公开证据 `results/phase16b/`（报告、summary、UI inspection、tables、pipeline_contract）无本机绝对路径；真实受限/本地谱产物仅存 `data_local/phase16b/`；完整测试 322 passed/6 skipped，ruff/compileall 通过。

**Phase 16B 状态**：Gate `PASS_FOR_SOFTWARE_AND_PROTOCOL_SCOPE_DEVICE_VALIDATION_BLOCKED`；PlasmaState v0.2 动态气体导出、光谱 v0.2 严格协议与混合背景、流水线、批量编排、六模块 Workbench/CLI 一致性与本地域内真实周期证据通过；`contract_test` 非物理、外部谱仅本地模型假设，器件级验证保持 BLOCKED；详见 [phase16b_pvd_spectral_workbench.md](phase16b_pvd_spectral_workbench.md) 与 [validation_phase16b.md](validation_phase16b.md)。

---

## Phase 16C：统一语义、EEDF 协议、内容指纹、严格周期性与四标准算例平台（软件平台/合成基准范围完成；器件级验证 BLOCKED）

基线：Phase 16B PR #11 最新分支 `e387633`；分支：`feat/phase16c-platform`。

- **WP1 统一 PlasmaState v0.2 语义与交接迁移**：定义语义版本 `0.2.0-unified-effective-lumped-neutral-inclusive`；`Ar_total_neutral` 包含有效 `Ar*`、元素总量为中性（含有效池/能级子集）加电荷加权离子总量、Cu 分辨能级子集替代中性求和、金属总量按元素求和、`species_totals_m3` 仅允许规范键；旧 v0.1 与旧 v0.2 仅基态 Ar 总量迁移并记录 provenance；已声明统一语义但总量陈旧/不一致直接拒绝；Phase 16A 交接只读校验/转换并迁移旧 Ar 总量，禁止有效 `Ar*` 作为光谱能级。
- **WP2 EEDF/双群电子消费协议**：请求/响应 `eedf` 协议段 `phase16c_v1`，表示区分标量平均温度、表格 EEDF、双群有效与组合；真实支持标志必须与实际数据/表示一致，伪造表示拒绝；`mean_temperature_approximation_is_real_eedf_support=false`；策略 `auto_strict`（默认）/`acknowledged_mean_temperature_approximation`/`require_tabulated_eedf`/`require_two_group_effective`，不静默忽略电子群；`contract_test` 显式非物理策略并校验响应扩展。
- **WP3 内容/代码/配置指纹与缓存失效**：`fingerprints.py`（`pvdplasmatwin_content_fingerprints_v1`）计算包代码、模型资产、外部 ArSpecTwin 代码、配置、消费脚本/请求/数据集内容哈希；流水线响应校验与外部消费缓存、批量缓存（`BATCH_CACHE_VERSION=0.2.0`）纳入指纹，配置内容原地修改等变化使旧缓存失效并重跑。
- **WP4 严格周期性元数据**：`periodicity.py` 定义 `pvdplasmatwin_periodicity_metadata 0.1.0`；仅元数据显式、一致、时间跨度等于声明周期且选中全部时间索引时 `complete_period=true`；普通瞬态/缺失元数据/周期未收敛/网格不匹配/周期子集均显式降级并给出原因，脉冲积分仅完整周期可用，稳态单时间状态提供稳态时间平均且不伪称脉冲积分。
- **WP5 四标准算例与光谱流水线**：`standard_cases.py` 与 CLI `standard-cases` 实现 `pure_ar_steady`、`ar_al_dcms_mode_b`、`ar_cu_dcms_mode_b`、`ar_al_hipims_trapezoid`（真实放电后端 + 打包配置；HiPIMS 61×2=122 条记录、区域权重 `IR=0.25/bulk=0.75`、梯形脉冲积分）；`spectral-aline-handoff` 适配 Phase 16A 交接；公开默认 `contract_test`（非物理协议测试），可切换只读 `external_consumer`；本地真实 A 线交接域内子集 4 条真实物理谱校验通过，完整 31 点周期因余辉最低 Te 约 0.091 eV 低于外部模型声明连续域 `[1.0, 4.5] eV` 显式拒绝（BLOCKED）。
- **WP6 Workbench 与任务恢复/诊断/导出增强**：状态模块元数据预览、JSON/NPZ/ZIP 下载、Te/ne 演化图；批量模块失败任务重试（修复后仅重跑失败任务）；虚拟光谱模块 EEDF 策略、周期性/脉冲适用性、诊断谱线图（前 3 条）与 JSON/CSV/ZIP 下载；验证模块显示 Phase 16C 摘要；全部调用真实后端。
- **WP7 CI/可安装性/CLI/快速开始与回归**：标准算例配置打包进 wheel 并与 `examples/configs/` 同步测试；`info` 增加 Phase 16C 模型/状态；CI 增加 Phase 16B/16C 验证、`standard-cases` CLI smoke 与隔离 wheel 安装 CLI 端到端 smoke；新增 `docs/quickstart.md`、`docs/phase16c_platform.md`、`docs/validation_phase16c.md` 与 ADR-0019。
- **验证**：`scripts/run_phase16c_validation.py` 9 项检查（8 PASS + 1 `PASS_LOCAL_ONLY`，0 FAIL），gate `PASS_FOR_SOFTWARE_PLATFORM_AND_SYNTHETIC_BENCHMARK_SCOPE_PHYSICAL_VALIDATION_BLOCKED`；公开证据 `results/phase16c/` 无本机绝对路径/受限数据，完整本地状态/谱/缓存仅在 gitignored `data_local/phase16c/`。

**Phase 16C 状态**：软件平台与合成基准范围通过（统一语义/迁移、EEDF 严格协议、指纹与缓存失效、严格周期性、四标准算例、Workbench/CLI 端到端、可安装性与证据卫生）；公开标准算例为 `contract_test` 非物理协议测试；本地真实 A 线交接仅域内子集真实物理谱，完整周期域外 BLOCKED；不修改 A 线物理方程、不构建金属 CR、不修改 ArSpecTwin、器件级验证保持 BLOCKED；详见 [phase16c_platform.md](phase16c_platform.md) 与 [validation_phase16c.md](validation_phase16c.md)。
