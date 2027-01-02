# PVDPlasmaTwin

面向磁控溅射与 PVD 工艺的**物理约束等离子体状态建模引擎**：从设备/工艺条件（功率、气压、气体、靶材、电压电流波形等）求解等离子体状态，并为后续反应溅射表面模型、数据同化与工艺优化提供统一状态接口。

> **当前状态：Phase 0–16C 已交付（Phase 0–15 见下方历史摘要；Phase 16C 完成统一 PlasmaState v0.2 总量语义与 Phase 16A 交接迁移、EEDF/双群严格消费协议、内容/代码/配置指纹与缓存失效、严格周期性元数据、四个标准算例（纯 Ar/Ar–Al DCMS/Ar–Cu DCMS/Ar–Al HiPIMS）时间/区域/脉冲光谱流水线、Workbench 任务恢复/诊断图/导出增强与 CI/可安装性/CLI/快速开始；公开标准算例 `contract_test` 为显式非物理协议测试，本地真实 A 线交接仅域内子集真实物理谱，完整周期因余辉低 Te 超出外部声明域 BLOCKED，器件级验证仍 BLOCKED；Phase 16B 完成 PlasmaState v0.2 加法契约与动态气体/双群/物种总量/能级子集导出、固定电荷态光谱 v0.2 严格协议与混合 Ar–Al/Cu 电荷账本、多时间点双区光谱流水线、批量编排/缓存/恢复、Workbench 六模块与 CLI/UI 一致性；`contract_test` 为显式非物理协议测试，外部 ArSpecTwin 仅只读子进程消费；无金属 CR、未修改 ArSpecTwin、器件级验证仍 BLOCKED），Phase 0–15 已交付（Phase 15 完成 Phase 14 审查缺陷关闭、真实 Cu Case I 0.15→1.0 连续延拓与严格目标周期全周期粒子/能量守恒（low-Te 截面扩展模型范围，published-fit 全周期可信仍未建立）、纯 Ar 固定电荷态 Ar I/Ar II 光谱闭环、主 IRM 可选中性气体/Ar*+Penning/双群电子、24 组自适应有效工况域（2 个物理有效可靠 Al 锚点、4 个数值可靠锚点、10 组数值失败显式保留）与 CLI/Workbench/能力清单同步；金属/Ar* 多物种固定态、evaluated Ar*/Cu 高激发态/Al 分辨数据与器件级验证仍 BLOCKED；Phase 14 完成电路有界残差/真实 Case 诊断与 0.75× 延拓、守恒中性气体候选闭合、Ar* 在线 Penning 与双群电子方程、PVD→ArSpecTwin 实际 Ar I/Ar II 理论光谱摘要；真实 1.0× 分辨 Cu 全周期、24 组全周期有效域图、WP3 evaluated 数据缺口与多物种消费端仍 BLOCKED；器件级 BLOCKED）（数值/软件、模块级真实物理数据/理论基准、文献条件对照与自洽闭合诊断；Phase 12 完成 WP0 单位/守恒/比值口径整改、保守 Cu 五态动力学、理论屏蔽库仑弹性、单区/两区/分辨能级对照、通量加权靶损失与 predicted 模式接口、低温余辉截面扩展、三案例 PlasmaState→OES 数据与 ArSpec 消费端阻塞探测；Phase 13 完成 WP0 六项审查整改、独立 5 态单区 IRM、电压控制串阻预测电流电路算例、Ar 稀化消融归因、162 组参数扫描与三案例 PlasmaState/ArSpec 请求；真实 Case I resolved 全周期未收敛、Ar* 在线动力学与 ArSpecTwin 消费端仍 BLOCKED，Al/Cu v0.5 文献同时间仍 NOT_MATCHED，器件级仍 BLOCKED；Phase 11 完成 Cu 速率有效域修正、供流维持判据与可信度标志、余辉/重燃诊断、离线动态 Cu 亚稳态耦合与碰撞网络审计、v0.4 严格同时间文献协议、CLI/Workbench/PlasmaState/ArSpec 接口闭合；Cu Case I 560 Hz 周期解供流不足且余辉 Te 低于 1 eV 有效域，0.15× 电流缩放模型范围主电流相位可信但全周期仍不可信，严格同时间文献 Al/Cu 均 NOT_MATCHED；器件级物理验证仍 BLOCKED）**：Phase 1 纯 Ar 0D 全局模型；Phase 2 Ar–Al/Cu DCMS + 模式 B + UQ/可辨识性反例；Phase 3 双区 HiPIMS IRM + 周期波形 + 时间分辨双区导出（`eedf=None`，schema v0.1）；Phase 4 Berg 反应溅射迁移至 `surface/` + PlasmaState↔Berg 稳态耦合 + N₂ 降阶化学边界；Phase 5 模式 C 合成多观测同化、受限域代理与物理精修、UQ/可辨识性、留出验证、Mode C 导出与仿真层工艺窗口优化；**Phase 6 数据需求/来源分类与混合可信度、物理闭合审查、标准化设备/工况配置、CSV 真实格式 HiPIMS 波形导入、显式外部数据/靶参数选择、统一 Streamlit 科研工作台、ArSpecTwin 文件适配规范与工程收口（软件版本 0.2.0；PlasmaState v0.1 schema 不变，ADR-0008）；Phase 7 接入 5 个本地受限真实物理数据集（NIFS/IEEJ Ar、LXCat Puech Ar、NIFS ALADDIN Ar I/II 与 Al/Cu 电离）、CC BY 4.0 文献靶溅射/自溅射/SEE 拟合、来源/许可/哈希元数据与摄取脚本、独立数据/模型/程序基准（速率积分、纯 Ar、Ar–Cu/Al DCMS、HiPIMS 真实数据与开放文献范围、独立 Berg 求解器）、HiPIMS 低 Te 有效域修复/多工况扫描/闭合敏感性/Bohm 诊断分布与 ArSpec 真实状态闭环（PlasmaState v0.1 schema 不变，ADR-0009）；**Phase 8 修正对地参考电势符号（靶 −350 V/+20 V 等离子体 → 370 eV）与 IRM 功率恒等式，接入 OPEN-ADAS ADF04 Al I/Cu I 激发直接 Maxwell 速率表（本地受限）进入能量方程，新增 CC BY 4.0 Cu 实验 Ar+ SEE 锚点与文献 HiPIMS 代理基准（Raadu 2011 / Gudmundsson 2022，非完整波形验证），修复电离数据集极值比/相对差语义（ADR-0010）；Phase 9–15 见 [docs/roadmap.md](docs/roadmap.md)；Phase 16B 见 [docs/phase16b_pvd_spectral_workbench.md](docs/phase16b_pvd_spectral_workbench.md) 与 [ADR-0018](docs/decisions/ADR-0018-phase16b-plasma-state-v0.2-and-spectral-protocol.md)；Phase 16C 见 [docs/phase16c_platform.md](docs/phase16c_platform.md)、[docs/validation_phase16c.md](docs/validation_phase16c.md)、[docs/quickstart.md](docs/quickstart.md) 与 [ADR-0019](docs/decisions/ADR-0019-phase16c-unified-plasma-state-eedf-fingerprints-periodicity.md)。**
> **边界**：仓库内置的合成 Ar/Al/Cu 速率、靶闭合、波形与观测仅用于数值/软件基准；Phase 7–11 的本地受限真实物理数据、OPEN-ADAS ADF04、数字化波形、Gudmundsson/Bogaerts/Raadu 本地提取表及 Marcak Al SEE 仅保存在 gitignored `data_local/`（公开仓库只保留来源/许可/哈希/解析代码与可再分发资产如 CC BY 4.0 Cu SEE、BEB 理论 Ar* 数据）；文献工况对照仍含显式未解析/模型映射假设，**未连接真实设备、未做闭环控制、未完成器件级/实验物理验证，器件级验证仍 BLOCKED**。

[![ci](https://github.com/linkeyFuns/PVDPlasmaTwin/actions/workflows/ci.yml/badge.svg)](https://github.com/linkeyFuns/PVDPlasmaTwin/actions/workflows/ci.yml)

---

## 1. 项目边界与已确认决策

- **独立开发**：不依赖、不调用、不导入 ArSpecTwin；未来协作仅通过版本化 JSON/NPZ/CSV 文件与契约交换，不修改 ArSpecTwin 源码。
- **Phase 1（纯 Ar）**：0D 全局模型，物种 `Ar / Ar+ / e + Maxwell EEDF`，可选显式标注的集总 `Ar*` 有效池（不是光谱能级）。
- **Phase 2（Ar–Al/Cu DCMS，模式 B）**：物种 `Ar / Ar+ / M / M+ / e`（`M=Al, Cu`）；金属溅射/电离、二次电子产额有效闭合、金属电离能量损失、DC 平均 `V/I → P_abs=η_abs|V|I` 与 `I=e A_t(1+γ)Γ_t`。
- **Phase 16B（PVD 光谱与工艺工作台）**：见 [docs/phase16b_pvd_spectral_workbench.md](docs/phase16b_pvd_spectral_workbench.md)、[docs/validation_phase16b.md](docs/validation_phase16b.md)、[ADR-0018](docs/decisions/ADR-0018-phase16b-plasma-state-v0.2-and-spectral-protocol.md)、[docs/workbench.md](docs/workbench.md)。PlasmaState v0.2 纯加法契约（动态气体密度/内能、双群电子、物种总量、已分辨能级子集；旧 v0.1 迁移）与 Phase 15 动态气体导出（温度/压力随周期变化，不再固定）；固定电荷态光谱 v0.2 严格非有限值/身份/数据版本/适用域/约束与外部源汇区分校验，混合 Ar–Al/Cu 背景保留真实 `ne` 与完整离子电荷账本；多时间点双区光谱流水线（`contract_test` 非物理协议测试、`precomputed` 精确身份匹配、`external_consumer` 只读子进程）输出时间分辨/空间加权/梯形脉冲积分谱；批量编排/缓存完整性校验/状态/故障恢复；Workbench 六模块 `设备与工况 / 物理求解 / 等离子体状态 / 工况空间 / 虚拟光谱 / 验证与数据` 与 CLI `spectral-run`/`batch-*` 请求身份一致；不构建金属 CR、不把有效 `Ar*` 映射真实能级、不修改 ArSpecTwin 仓库；外部谱仅本地模型假设，器件级验证仍 BLOCKED。
- **Phase 16C（统一语义、EEDF 协议、内容指纹、严格周期性与四标准算例平台）**：见 [docs/phase16c_platform.md](docs/phase16c_platform.md)、[docs/validation_phase16c.md](docs/validation_phase16c.md)、[docs/quickstart.md](docs/quickstart.md)、[ADR-0019](docs/decisions/ADR-0019-phase16c-unified-plasma-state-eedf-fingerprints-periodicity.md)。`PlasmaState v0.2` schema 不变但增加语义版本 `0.2.0-unified-effective-lumped-neutral-inclusive`：`Ar_total_neutral` 包含有效 `Ar*`、元素总量为中性（含有效池/能级子集）+电荷加权离子、Cu 分辨能级子集替代中性求和、金属总量按元素求和，兼容迁移旧 v0.1/旧 v0.2 仅基态 Ar 总量并拒绝已声明统一语义但陈旧的 manifest；Phase 16A 周期交接只读校验/转换。EEDF 协议 `phase16c_v1` 严格区分真实表格 EEDF/双群支持与平均温度近似，策略 `auto_strict`（默认）/显式确认近似/要求表格 EEDF/要求双群，不静默忽略电子群。指纹 `pvdplasmatwin_content_fingerprints_v1` 覆盖包代码/模型资产/外部代码/配置/消费脚本并进入外部消费与批量缓存键（`BATCH_CACHE_VERSION=0.2.0`）。周期性元数据 `pvdplasmatwin_periodicity_metadata 0.1.0` 仅显式一致且选中全部时间网格时允许完整周期/脉冲积分，普通瞬态永不被推断为完整周期。四标准算例 `pure_ar_steady`/`ar_al_dcms_mode_b`/`ar_cu_dcms_mode_b`/`ar_al_hipims_trapezoid`（61×2=122 条记录、`IR=0.25/bulk=0.75`、梯形脉冲积分）通过 CLI `standard-cases` 复跑；`spectral-aline-handoff` 适配 Phase 16A 交接。Workbench 增加状态元数据预览/JSON/NPZ/ZIP 导出、Te/ne 演化图、失败批量任务重试、EEDF 策略、诊断谱线图与完整提交导出、Phase 16C 摘要；`info` 同步 Phase 16C 模型/状态；wheel 打包标准算例配置，CI 增加 Phase 16B/16C 验证、`standard-cases` smoke 与隔离 wheel 安装端到端 smoke。边界：公开标准算例默认 `contract_test` 显式非物理协议测试；本地真实 A 线交接仅域内子集 `time_indices=[1,2]`（4 条记录）为真实物理谱，完整 31 点周期因余辉最低 Te 约 0.091 eV 低于外部模型声明连续域 `[1.0, 4.5] eV` 显式拒绝（BLOCKED）；不修改 A 线物理方程/ArSpecTwin、不构建金属 CR、不把有效 `Ar*` 映射真实能级；器件级验证保持 BLOCKED。
- **Phase 15（综合放电物理、固定电荷态光谱闭环与自适应有效工况域）**：见 [docs/phase15_integrated_physics_and_fixed_state_spectrum.md](docs/phase15_integrated_physics_and_fixed_state_spectrum.md)、[docs/validation_phase15.md](docs/validation_phase15.md)、[ADR-0017](docs/decisions/ADR-0017-phase15-integrated-physics-fixed-charge-state-spectrum.md)。关闭 Phase 14 审查缺陷；真实 Cu Case I 0.15→1.0 连续延拓与严格目标周期守恒（最终状态变化 4.10e-5、闭合 6.82e-8、脉冲能量不平衡 2.88e-8）；纯 Ar 固定电荷态 Ar I/Ar II 光谱闭环（输入粒子数相对误差 <1e-15、电荷中性、精确物种线 7422/773）；主 IRM 可选中性气体（state_size 10→12）、动态 Ar*+在线 Penning/逐级电离、不重复计数双群电子（默认关闭，不写入 PlasmaState schema）；24 组自适应有效工况域（预算 15/30/60、热启动、checkpoint；14 完成/10 数值失败；2 个物理有效可靠 Al 锚点，Cu 锚点有效域外单独列数值可靠）；金属/Ar* 多物种固定态、evaluated Ar*/Cu 高激发态/Al 分辨数据与器件级验证保持 BLOCKED。
- **Phase 14（放电物理闭合、有效工况域与跨仓库光谱联动）**：见 [docs/phase14_physics_closure_valid_domain_and_cross_repo_spectrum.md](docs/phase14_physics_closure_valid_domain_and_cross_repo_spectrum.md)、[docs/validation_phase14.md](docs/validation_phase14.md)、[ADR-0016](docs/decisions/ADR-0016-phase14-physics-closure-valid-domain-and-cross-repo-spectrum.md)。合并 PR #6→#7→#8；串联电阻有界 brentq 与残差/合规极限；真实 Case I BDF/Radau 失败分量（ir_cu_2d5_density_m3=inf）与 0.15→0.75× 延拓；新增守恒中性气体、Ar* 在线 Penning、冷热双群电子候选模型；只读 ArSpecTwin R4.11 得到 PVD 纯 Ar→Ar I/Ar II 理论谱（82655 线，节点投影 2.5 eV，本地全谱 data_local/phase14）；真实 1.0× 分辨 Cu、24 组全周期收敛图与多物种固定态消费端保持 BLOCKED。
- **Phase 13（多物理放电闭合与光谱链路建设）**：见 [docs/phase13_multiphysics_closure_and_oes_chain.md](docs/phase13_multiphysics_closure_and_oes_chain.md)、[docs/validation_phase13.md](docs/validation_phase13.md)、[ADR-0015](docs/decisions/ADR-0015-phase13-multiphysics-closure-and-spectral-chain.md)。修复 Cu 基态契约/文献实际时间校验/证据相对路径/电流功率导出口径/三级碰撞审计/CI Phase11–13；新增真正单区 IRM、电压控制+串联电阻预测电流算例（23 周期、预测 9.29 A vs 参考 20.59 A、完整电路能量预算、模型范围内全周期可信）、Ar 稀化消融（rc=10→99.9%，rc=0→0.3%）、162 组参数扫描（120 完成均非维持、42 数值失败独立未知，点火段供给不足）；真实 Case I resolved 全周期第 3 周期失败留证；ArSpecTwin 消费端无 reader/固定价态约束保持 BLOCKED。
- **Phase 12（可用磁控溅射物理模型收敛）**：见 [docs/phase12_usable_magnetron_convergence.md](docs/phase12_usable_magnetron_convergence.md)、[docs/validation_phase12.md](docs/validation_phase12.md)、[ADR-0014](docs/decisions/ADR-0014-phase12-resolved-kinetics-closures-strict-ratio.md)。修复 Cu 绝对布居守恒/功率单位/Cu⁺:Ar⁺ 验收口径；新增公开理论屏蔽库仑弹性、保守 Cu(2S,2D5,2D3,2P,Cu+) 动力学、Fig.1 能损残差审计（不拟合）与低温 ALADDIN 截面积分审计；IRM 通量加权靶损失、predicted 模式接口、resolved_cu 反耦合能级（2D 动态/2P QSS/Ar+ 电荷转移）；单区→两区→分辨能级对照；三案例 PlasmaState/ArSpec 请求/示例图；ArSpecTwin 消费端无 reader/无固定价态约束，消费端 BLOCKED；显式低温截面扩展模型范围建立 0.15× resolved 全周期可信算例（published-fit scope 仍 false）；严格 published-fit 与真实 Case I 全周期可信仍未建立。
- **Phase 11（HiPIMS 放电维持机制与完整周期物理闭合）**：见 [docs/phase11_hipims_maintenance_credibility_closure.md](docs/phase11_hipims_maintenance_credibility_closure.md)、[docs/validation_phase11.md](docs/validation_phase11.md)、[ADR-0013](docs/decisions/ADR-0013-phase11-hipims-maintenance-credibility-and-collision-network.md)。Cu 有效域改为发表区间 1–7 eV（与 Ar 交集 1–5 eV）；维持判据为 Bohm 供流/输入电流比并覆盖 imposed/bohm_limited；余辉/重燃粒子预算定量解释 Case I 不能维持；新增离线单向动态 Cu(2D5,2D3,2P) 亚稳态周期 ODE 与碰撞网络缺口审计；v0.4 严格同时间文献比较下 Al/Cu 均 NOT_MATCHED；可信度标志传播至 PlasmaState 与 ArSpec 请求，`device_validation_eligible=False`。
- **Phase 10（自洽电流闭合、Cu 约化网络、两通道功率沉积与文献工况对照）**：见 [docs/phase10_self_consistent_closure_and_cu_network.md](docs/phase10_self_consistent_closure_and_cu_network.md)、[docs/validation_phase10.md](docs/validation_phase10.md)、[ADR-0012](docs/decisions/ADR-0012-phase10-self-consistent-current-closure-cu-network-power-deposition-and-literature-conditions.md)。`current_closure` 增加 `bohm_limited`（默认 `imposed` 回归）；本地 Gudmundsson 2022 Cu 低激发/电离/逐级电离网络（Eq.3 复核，ε_c 175.8→33.6 eV，ADF04 保留对照）；`two_channel` 功率沉积（简化模型保留）；事件检测/失败快照/真实连续延拓；Raadu 2011 Al 与 Gudmundsson 2022 Cu Case I 真实几何/数字化波形文献条件对照（不声称装置验证）；Ar* 需求拆分为电离/猝灭共 28 项。
- **Phase 9（物理可信度收敛与 Cu-HiPIMS 诊断）**：见 [docs/phase9_physics_credibility_convergence.md](docs/phase9_physics_credibility_convergence.md)、[docs/validation_phase9.md](docs/validation_phase9.md)。低电压功率闭合修复；Al/Cu ε_c 独立基准（Cu 缺低能亚稳态/弹性通道）；Cu-HiPIMS 实际周期求解失败与激发连续延拓诊断；BEB Ar* 理论数据（猝灭仍缺）；本地 Marcak Al SEE 锚点；自离子 SEE 假设显式标记；当前数据状态统一。
- **Phase 8（物理数据补全与文献代理基准）**：见 [docs/phase8_physics_data_and_closure.md](docs/phase8_physics_data_and_closure.md)、[docs/validation_phase8.md](docs/validation_phase8.md)。修正对地参考电势符号与 IRM 功率闭合；OPEN-ADAS ADF04 Al/Cu 激发仅本地摄取（不可再分发）；Cu 实验 SEE 锚点公开（CC BY 4.0）；文献 HiPIMS 基准为显式假设代理；器件级验证仍 BLOCKED。
- **Phase 7（物理数据与独立基准）**：见 [docs/phase7_data_and_benchmarks.md](docs/phase7_data_and_benchmarks.md)、[docs/validation_phase7.md](docs/validation_phase7.md)。真实外部数据（LXCat Puech、NIFS/IEEJ、NIFS ALADDIN）仅本地 `data_local/` 摄取与调用（raw 不入公开仓库）；公开新增 CC BY 4.0 文献靶闭合 `ar_al_cu_literature_targets_v0.1`；模块级独立基准通过，器件级物理验证仍 BLOCKED。
- **Phase 6（数据可信度、物理审查与统一工作台）**：见 [docs/phase6_audit.md](docs/phase6_audit.md)、[docs/data_requirements.md](docs/data_requirements.md)、[docs/validation_phase6.md](docs/validation_phase6.md)、[docs/workbench.md](docs/workbench.md)、[docs/interop/arspec_cr_request_v0.1.md](docs/interop/arspec_cr_request_v0.1.md)。六类 source_class + 保守混合可信度；显式外部速率/靶 manifest；机器可读模型能力/适用域声明；命令行 `run-case`/`hipims-periodic --waveform-csv`/`data-requirements`/`model-capabilities`/`literature-benchmarks`/`arspec-request`；数值验证与物理验证分离，独立文献基准 **BLOCKED**（无许可真实数据，严禁合成替代）；许可证状态见 [docs/license_review.md](docs/license_review.md)（Phase 7 所有者确认 MIT，已添加 `LICENSE` 与 `THIRD_PARTY_DATA.md`）。
- **Phase 5（模式 C 与代理，合成）**：全部观测、OES 标定、噪声、参数与留出工况为合成基准；`ModeCObservationModel` 融合电学电流诊断、Ar OES 代理与金属吸收/密度；渐进融合秩 1/3→2/3→3/3；代理为受限参数盒 Chebyshev 响应面（3^3 物理节点），仅搜索/剖面加速，最终参数/协方差/状态由物理模型精修/校验；`export_mode_c_state` 复用 PlasmaState v0.1（mode C + 不确定度 + provenance）；仿真层 N₂ 工艺窗口优化；无真实数据/设备/闭环。
- **Phase 4（Berg 反应溅射，表面/耦合）**：`surface/` 迁移 Berg 三态 ODE/解析 Jacobian/稳态折叠/动态扫描/守恒预算/反演；默认 `al_n2_synthetic`（N₂ 标准摩尔质量 0.0280134 kg/mol，AlN z=1，0.5 N₂/位点，全部表面参数合成）；`PlasmaState` 提供靶离子通量（由电流/电压与靶闭合重建）、离子能量、双区 IR/bulk Ar 稀薄化因子；表面反馈 `metal_yield_factor`/`see_yield_factor` 缩放靶金属产额与 SEE；稳态迭代耦合。N₂ 仅作分子反应气体，不解析 N/N₂⁺ 等离子体化学、N₂ CR/光谱、空间/亚表面动力学；`PlasmaState` 无 N₂ 字段（schema 不变，N₂/覆盖率/反馈存于耦合 provenance/结果）。
- **Phase 3（HiPIMS IRM，周期波形）**：双区 0D（IR 电离区 + bulk 体区，每区 5 态）；周期 `V(t)/I(t)` 波形；电学功率显式拆分为离子靶/SEE 鞘层/等离子体势与 SEE/其他有效加热（`P_abs≤P_elec`；efficiencies equal 时退化为 `η_abs|V|I`）；气体稀薄化与自溅射有效闭合；周期 BDF 稳态迭代与脉冲能量闭合；时间分辨双区 `PlasmaState`（`IR/bulk`、`eedf=None`）。不解析空间/PIC/磁控几何、第一性原理气体加热、反应溅射、金属 CR 光谱。
- **金属光谱另立任务**：Al/Cu 金属 CR 与光学发射光谱不在当前仓库范围。
- **多 Agent 协作**：以 [AGENTS.md](AGENTS.md) 为共同约束，以 [docs/plasma_state_contract.md](docs/plasma_state_contract.md) 为共享接口契约；共享文件修改需说明。
- **旧项目归档**：原 PVDStateLab 保留在 [legacy/pvdstatelab](legacy/pvdstatelab/README.md)（标签 `pvdstatelab-v0.1.0`）；新主线不导入 legacy。

Phase 7 真实数据接入与独立基准见 [docs/phase7_data_and_benchmarks.md](docs/phase7_data_and_benchmarks.md)、[docs/validation_phase7.md](docs/validation_phase7.md)；完整计划与闸门见 [docs/roadmap.md](docs/roadmap.md)；Phase 2 模型见 [docs/metal_model.md](docs/metal_model.md)、[docs/inference_uq.md](docs/inference_uq.md)、[docs/validation_phase2.md](docs/validation_phase2.md)。

---

## 2. 安装与快速检查

要求 Python 3.11+（在 Python 3.13 下开发与测试）。

```bash
python -m venv .venv
# Git Bash / Linux / macOS:
.venv/Scripts/python.exe -m pip install --upgrade pip      # Linux/macOS: .venv/bin/python
.venv/Scripts/python.exe -m pip install -e ".[dev]"
```

测试与验证：

```bash
python -m pytest -q
python scripts/run_validation.py          # Phase 1：results/ 图表、表、导出状态、phase1_report.md（约 10 s）
python scripts/run_phase2_validation.py   # Phase 2：results/phase2_report.md、phase2_validation_summary.json、phase2/（约 21 s）
python scripts/run_phase3_validation.py   # Phase 3：results/phase3_report.md、phase3_validation_summary.json、phase3/（约 17 s）
python scripts/run_phase4_validation.py   # Phase 4：results/phase4_report.md、phase4_validation_summary.json、phase4/（约 9 s）
python scripts/run_phase5_validation.py   # Phase 5：results/phase5_report.md、phase5_validation_summary.json、phase5/（约 30 s）
python scripts/run_phase6_validation.py   # Phase 6：results/phase6_report.md、phase6_validation_summary.json、phase6/（约 25 s）
python scripts/ingest_local_physical_data.py                 # Phase 7：本地受限 raw 数据 -> data_local/rates（需先放置带许可 raw）
python scripts/run_phase7_validation.py --require-local-data   # Phase 7：results/phase7_report.md、phase7_validation_summary.json、phase7/（约 90 s）
python scripts/run_phase8_validation.py --require-local-data   # Phase 8：results/phase8_report.md、phase8/（需先摄取 OPEN-ADAS/ALADDIN 本地数据）
python scripts/run_phase9_validation.py --require-local-data   # Phase 9：results/phase9_report.md、phase9/（含 Cu-HiPIMS 失败/延拓诊断）
python scripts/run_phase10_validation.py --require-local-data  # Phase 10：results/phase10_report.md、phase10/（电流闭合/Cu 网络/功率/延拓/文献条件对照）
python scripts/run_phase11_validation.py --require-local-data  # Phase 11：results/phase11_report.md、phase11/（可信度整改/余辉/动态 Cu 亚稳态/审计/严格文献）；约 4–5 分钟，文献不匹配时退出码 1
python scripts/run_phase12_validation.py --require-local-data  # Phase 12：results/phase12_report.md、phase12/（WP0–WP5/三案例状态/ArSpec 边界/双容差）；约 1.5–2.5 分钟，未达全部目标时退出码 1
python scripts/run_phase13_validation.py --require-local-data  # Phase 13：results/phase13_report.md、phase13/（审查整改/单区/电路预测/稀化消融/162 工况扫描/ArSpec 边界）；约 1.5–2 分钟
python scripts/run_phase14_validation.py --require-local-data  # Phase 14：results/phase14_report.md、phase14/（审查整改/真实 Case 诊断/中性气体/Ar*+Penning/双群/扫描/跨仓库光谱）
python scripts/run_phase15_validation.py --require-local-data  # Phase 15：results/phase15_report.md、phase15/（固定电荷态光谱/真实延拓守恒/集成耦合/自适应工况域/同步）；需本地 ArSpecTwin 只读资产与受限数据
python scripts/run_phase16b_validation.py  # Phase 16B：results/phase16b/phase16b_report.md、phase16b_validation_summary.json、ui inspection、pipeline_contract、tables（本地域内真实证据可选）
python scripts/run_phase16c_validation.py  # Phase 16C：results/phase16c/phase16c_report.md、phase16c_validation_summary.json、standard_cases/、tables（本地真实 A 线证据仅 PASS_LOCAL_ONLY）
python scripts/run_phase16c_standard_cases.py --backend contract_test  # 四标准算例端到端复跑（公开默认非物理协议测试）
python -m ruff check src tests scripts       # 代码检查
python -m pvdplasmatwin.cli info
```

安装、wheel 隔离验证、四标准算例、自定义光谱、本地只读外部消费与常见问题见 [docs/quickstart.md](docs/quickstart.md)；Workbench 操作说明见 [docs/workbench.md](docs/workbench.md)。

Phase 1 CLI 快速检查：

```bash
python -m pvdplasmatwin.cli rates --te 2 3 4
python -m pvdplasmatwin.cli global-steady --power-W 200 --state-out out/steady_state.json
python -m pvdplasmatwin.cli global-transient --power-W 100 --step-to-power-W 400 --duration-s 0.5 --n-times 21
python -m pvdplasmatwin.cli global-scan --parameter gas_pressure_Pa --values 0.2 0.5 1.0 2.0
python -m pvdplasmatwin.cli validate-state out/steady_state.json
python -m pvdplasmatwin.cli app          # Streamlit 工作台（含 Phase 1 兼容页与 Phase 6 统一科研工作台）
```

Phase 2 Ar–金属 CLI 案例（模式 B DCMS）：

```bash
python -m pvdplasmatwin.cli metal-steady --target Al --mode B --voltage-V -350 --current-A 2 --efficiency 0.7 \
  --edge-to-center 0.5 --target-edge-to-center 0.92 --gas-exchange-per-s 50 --state-out out/al_steady.json
python -m pvdplasmatwin.cli validate-state out/al_steady.json
python -m pvdplasmatwin.cli metal-transient --target Al --mode B --voltage-V -350 --current-A 2 --efficiency 0.7 \
  --edge-to-center 0.5 --target-edge-to-center 0.92 --gas-exchange-per-s 50 --duration-s 0.01 --n-times 5
python -m pvdplasmatwin.cli metal-scan --target Cu --mode B --current-A 2 --efficiency 0.7 \
  --edge-to-center 0.5 --target-edge-to-center 0.5 --gas-exchange-per-s 50 --voltages -300 -400 -500 --csv-out out/cu_scan.csv
```

Phase 3 HiPIMS 周期波形与时间分辨双区导出 CLI：

```bash
python -m pvdplasmatwin.cli hipims-periodic --target Al --state-out out/hipims_al_periodic.json
python -m pvdplasmatwin.cli validate-state out/hipims_al_periodic.json
```

Phase 4 反应溅射 / Berg 表面耦合 CLI：

```bash
python -m pvdplasmatwin.cli berg-branch --case al_n2_synthetic --flow-sccm 0.8
python -m pvdplasmatwin.cli berg-coupled --state-id coupled_demo --state-out out/coupled_berg.json
python -m pvdplasmatwin.cli validate-state out/coupled_berg.json
```

Phase 6 统一工作流 / 文件适配 / 外部数据与靶参数 CLI：

```bash
python -m pvdplasmatwin.cli validate-config --device-config examples/configs/device_standard_dcms_v0.1.json \
  --condition-config examples/configs/condition_ar_al_dcms_mode_b_v0.1.json
python -m pvdplasmatwin.cli run-case --config examples/configs/condition_ar_al_dcms_mode_b_v0.1.json --output-dir out/dcms
python -m pvdplasmatwin.cli hipims-periodic --waveform-csv examples/waveforms/hipims_synthetic_waveform_v0.1.csv \
  --waveform-time-column time_us --waveform-voltage-column voltage_V --waveform-current-column current_A \
  --waveform-time-unit us --waveform-period-s 0.001 --state-out out/hipims_csv.json
python -m pvdplasmatwin.cli metal-steady --target Al --mode B --voltage-V -350 --current-A 2 --efficiency 0.7 \
  --ar-manifest data_local/rates/ar.manifest.json --metal-manifest data_local/rates/metal.manifest.json \
  --target-manifest data_local/targets/al_targets.json --allow-restricted-local --state-out out/al_real_external.json
python -m pvdplasmatwin.cli data-requirements
python -m pvdplasmatwin.cli model-capabilities --model ar_metal_0d_global_model
python -m pvdplasmatwin.cli literature-benchmarks
python -m pvdplasmatwin.cli arspec-request --input out/dcms/plasma_state.json --output out/arspec_request.json
python -m pvdplasmatwin.cli validate-arspec-request out/arspec_request.json
```

Phase 16B 批量编排 / 多时间点双区虚拟光谱 CLI 示例：

```bash
python -m pvdplasmatwin.cli batch-validate --spec examples/spectral/batch_example_v0.1.json
python -m pvdplasmatwin.cli batch-run --spec examples/spectral/batch_example_v0.1.json --output-dir out/phase16b_batch
python -m pvdplasmatwin.cli batch-status --output-dir out/phase16b_batch
python -m pvdplasmatwin.cli spectral-run --state out/phase16b_batch/tasks/pure_ar_steady/plasma_state.json \
  --output-dir out/phase16b_spectrum --backend contract_test --request-id phase16b-example \
  --created-utc 2027-01-02T00:00:00Z --no-transitions
python -m pvdplasmatwin.cli spectral-run --state out/periodic_dual_zone/plasma_state.json \
  --backend external_consumer --model-id <declared_model_id> --python-executable <arspectwin_python> \
  --asset-root <arspectwin_asset_root> --time-indices 1 2 3 4 --zone-weights-json '{"IR":0.1,"bulk":0.9}' \
  --request-id phase16b-local-in-domain
```

`contract_test` 仅生成显式标注的合成协议测试谱（`physical_spectrum=false`），用于无外部环境的环境验证；`external_consumer` 通过独立子进程只读调用外部 ArSpecTwin 环境，不导入也不修改 ArSpecTwin 仓库，结果仅模拟假设、非实验/器件验证，超出声明适用域会被拒绝。批量编排示例见 [examples/spectral/batch_example_v0.1.json](examples/spectral/batch_example_v0.1.json)。

Phase 16C 标准算例 / 严格周期 / 指纹缓存 / 外部 EEDF 策略 / A 线交接 CLI 示例：

```bash
# 四标准算例（纯 Ar、Ar–Al DCMS、Ar–Cu DCMS、Ar–Al HiPIMS；默认 contract_test 非物理协议测试）
python -m pvdplasmatwin.cli standard-cases --output-dir out/standard_cases --backend contract_test --summary-out out/standard_cases/summary.json
python -m pvdplasmatwin.cli standard-cases --output-dir out/hipims_case --case-id ar_al_hipims_trapezoid --backend contract_test
# 自定义状态光谱（EEDF 严格策略、周期/区域/脉冲参数）
python -m pvdplasmatwin.cli spectral-run --state out/standard_cases/ar_al_hipims_trapezoid/state/plasma_state.json \
  --output-dir out/custom_spectrum --backend contract_test --request-id phase16c-example \
  --created-utc 2027-01-02T00:00:00Z --time-indices 0 1 2 3 --zone-ids IR bulk \
  --zone-weights-json '{"IR":0.25,"bulk":0.75}' --eedf-policy auto_strict --no-transitions
# Phase 16A 周期交接只读适配（统一 v0.2 语义；可选仅域内子集）
python -m pvdplasmatwin.cli spectral-aline-handoff --handoff <phase16a_periodic_handoff.json> \
  --output-dir data_local/phase16c/aline_subset --backend contract_test --time-indices 1 2 --zone-ids IR bulk --save-state
```

`standard-cases` 的配置随 wheel 打包，隔离安装后可直接运行；公开运行 `physical_spectrum=false`，不得表述为物理/实验光谱。`--eedf-policy` 默认 `auto_strict`，可用 `acknowledged_mean_temperature_approximation`/`require_tabulated_eedf`/`require_two_group_effective`；只会严格拒绝或显式记录处理方式，不会静默忽略电子群。

Phase 7 真实数据（本地受限）与文献靶闭合 CLI 示例：

```bash
python -m pvdplasmatwin.cli rates --manifest data_local/rates/ar_nifs_ieej_20261224.manifest.json --allow-restricted-local --te 1 2 3 5
python -m pvdplasmatwin.cli run-case --config examples/configs/local_only/condition_pure_ar_real_nifs_ieej_v0.1.json --output-dir out/phase7_pure_ar
python -m pvdplasmatwin.cli run-case --config examples/configs/local_only/condition_ar_al_dcms_real_local_v0.1.json --output-dir out/phase7_dcms
python -m pvdplasmatwin.cli metal-steady --target Al --target-manifest src/pvdplasmatwin/data/manifests/ar_al_cu_literature_targets_v0.1.json --mode B --voltage-V -350 --current-A 2 --efficiency 0.7 --state-out out/al_lit_target.json
```

CLI 默认使用内置**合成**速率/靶数据；真实/受限数据请按 [docs/rate_data.md](docs/rate_data.md) 与 [docs/data_requirements.md](docs/data_requirements.md) 在本地 `data_local/` 摄取/准备带来源 manifest，并通过 `--ar-manifest`/`--metal-manifest`/`--target-manifest`/`--allow-restricted-local` 显式使用。自定义真实靶参数也可通过 Python API 的 `MetalTarget`/`load_target_manifest` 提供并带来源。`demo-state` 仍是仅用于契约演示的合成占位状态；示例 CSV 波形 `examples/waveforms/hipims_synthetic_waveform_v0.1.csv` 为合成格式样例，不是实测波形。

---

## 3. 仓库结构

```text
PVDPlasmaTwin/
├── AGENTS.md                     # 多 Agent 协作与工程红线（先读）
├── CONTRIBUTING.md               # 分支、提交、PR、ADR、发布流程
├── app.py                        # Streamlit 入口（纯 Ar 兼容页 + Phase 6/16B 六模块统一科研工作台）
├── examples/                     # 标准化 device/condition 配置、合成 CSV 波形样例与 Phase 16B 批量/光谱示例
├── pyproject.toml / requirements.txt
├── src/pvdplasmatwin/
│   ├── state/                    # PlasmaState v0.2 加法契约：species、EEDF、校验、JSON+NPZ I/O（兼容 v0.1 迁移）
│   ├── discharge/                # global_ar.py / solver.py / power.py（Phase 1）；global_ar_metal.py / metal_solver.py（Phase 2）；irm.py / irm_solver.py（Phase 3）
│   ├── surface/                  # Phase 4 Berg 反应溅射表面模型、稳态/动态/扫描、反演与 PlasmaState 双向耦合
│   ├── inference/                # Phase 2：有界 NLS/可辨识性/轮廓似然/局部 UQ；Phase 5：模式 C 同化、Chebyshev 代理、工艺窗口优化
│   ├── data/                     # 速率/靶 manifest/哈希/许可、本地摄取、external.py 真实格式解析、本地来源元数据与 CC BY 文献靶
│   ├── export.py                 # 纯 Ar/Ar–金属/HiPIMS/Phase 15 扩展结果 → PlasmaState v0.1/v0.2（A/B/C + 统一语义/周期元数据/数据可信度/能力元数据）
│   ├── capabilities.py / workflows.py / interop.py / fingerprints.py / periodicity.py / spectral_consistency.py / spectral_pipeline.py / standard_cases.py / batch.py / analysis.py  # 模型能力声明、配置运行器、ArSpec 文件适配与 A 线交接、内容指纹、严格周期性、光谱校验与流水线、四标准算例、批量编排、状态演化分析
│   ├── data/standard_cases/      # Phase 16C 四标准算例配置（随包打包，与 examples/configs 同步）
│   ├── visualization/            # Plotly 图（figures.py）+ Phase 1/2/3 matplotlib 报告图
│   ├── app/                      # Phase 1 兼容页 + Phase 6/16B/16C 六模块统一科研工作台（unified_workbench.py）
│   └── cli.py                    # info/rates/ingest-rates/global-* / metal-* / hipims-periodic / berg-* / run-case / validate-config / data-requirements / model-capabilities / literature-benchmarks / arspec-request / spectral-run / spectral-aline-handoff / standard-cases / batch-validate / batch-run / batch-status / app
├── tests/                        # 契约、数据、全局模型、求解器、导出、推理/UQ、CLI、界面、仓库治理
├── docs/
│   ├── architecture.md           # 分层、依赖方向、接口边界
│   ├── roadmap.md                # Phase 0–16C、闸门与当前状态
│   ├── plasma_state_contract.md  # PlasmaState v0.2 契约（含统一语义、周期性元数据与 v0.1/旧 v0.2 迁移）
│   ├── phase16b_pvd_spectral_workbench.md # Phase 16B PlasmaState v0.2/光谱协议 v0.2/流水线/批量/Workbench
│   ├── validation_phase16b.md    # Phase 16B 验证、UI 检查与证据
│   ├── phase16c_platform.md      # Phase 16C 统一语义/EEDF 协议/指纹/周期性/标准算例/Workbench/CI
│   ├── validation_phase16c.md    # Phase 16C 验证、四标准算例、本地 A 线证据与局限
│   ├── quickstart.md             # Phase 16C 安装、CLI、Workbench、标准算例与只读外部消费快速开始
│   ├── rate_data.md              # 速率 manifest、积分公式、本地摄取与合成基准警告
│   ├── global_model.md / solver.md / export_and_ui.md   # Phase 1 模型/求解/导出
│   ├── metal_model.md            # Phase 2 Ar–Al/Cu 模型、模式 B、靶闭合与 CLI/导出
│   ├── inference_uq.md           # Phase 2 反演、轮廓似然、局部 UQ 与电学不可辨识反例
│   ├── irm_model.md              # Phase 3 双区 HiPIMS IRM、波形、SEE 加热拆分、稀薄化/自溅射、周期求解与导出
│   ├── berg_surface.md           # Phase 4 Berg 迁移、N₂/AlN 降阶化学、双向耦合与边界
│   ├── data_provenance.md        # 数据来源、许可与公开仓库红线
│   ├── validation.md             # Phase 0–1 验证与 G1
│   ├── validation_phase2.md      # Phase 2 验证、有限域与 G2
│   ├── validation_phase3.md      # Phase 3 验证、有限域与 G3
│   ├── validation_phase4.md      # Phase 4 验证、有限域与 G4
│   ├── data_assimilation.md      # Phase 5 模式 C 观测模型、融合、UQ、代理精修、Mode C 导出与工艺窗口
│   ├── validation_phase5.md      # Phase 5 验证与有限域
│   └── decisions/                # ADR-0001..0019
├── scripts/run_validation.py     # Phase 1 一键复算
├── scripts/run_phase2_validation.py  # Phase 2 一键复算
├── scripts/run_phase3_validation.py  # Phase 3 一键复算
├── scripts/run_phase4_validation.py  # Phase 4 一键复算
├── scripts/run_phase5_validation.py  # Phase 5 一键复算
├── scripts/run_phase6_validation.py  # Phase 6 一键复算（数据/审查/波形/配置/文献门/互操作/UI/工程）
├── scripts/ingest_local_physical_data.py / run_phase7_validation.py  # Phase 7 本地真实数据摄取与独立基准复算
├── scripts/arspec_fixed_charge_state_consumer.py / run_phase16b_validation.py / run_phase16c_validation.py / run_phase16c_standard_cases.py  # 只读外部消费脚本与 Phase 16B/16C 验证/标准算例复算
├── results/                      # phase1–phase16c 报告、摘要、图、表、状态、标准算例产物与有限域登记
├── .github/                      # CI（pytest + CLI smoke + Phase 1/2/6/15/16B/16C validation + 隔离 wheel 安装 smoke）与 PR 模板
└── legacy/pvdstatelab/           # 原 PVDStateLab v0.1.0 归档（只读参考）
```

---

## 4. PlasmaState v0.2（共享接口；兼容加载 v0.1）

- **形态**：JSON manifest + NPZ 数组（`allow_pickle=False`）；数组形状 `(n_times, n_zones)`。
- **单位口径**：SI 为主；电子温度/平均能量/EEDF 能量用 eV，气体温度用 K。
- **规范物种**：`Ar, Ar+, Ar*, Al, Al+, Cu, Cu+`；Phase 1 启用 `Ar/Ar+/Ar*`；Phase 2 Ar–金属模型使用 `Ar, Ar+, M, M+, e`（`Al/Al+` 或 `Cu/Cu+`）。
- **EEDF**：`energy_eV` 严格递增非负，`probability_per_eV` 满足 ∫f(E)dE=1（容差 `1e-6`）；稳态带 Maxwell EEDF，瞬态无 EEDF（v0.1 限制）。
- **Phase 16B 映射**：`PlasmaState` schema `0.2.0`（纯加法）：新增可选 `gas_density_m3`、`gas_internal_energy_density_J_m3`（满足 $P=n_gk_BT$、$u=\frac32 n_gk_BT$）、`electron_groups`（冷/热/主群守恒闭合、不重复计数）、`species_totals_m3`（Ar/Al/Cu 核/总量）与 `level_populations_m3`（仅真实分辨能级，禁止有效集总 `Ar*`）；Phase 15 动态气体扩展态导出逐时间/逐区动态温度/压力而非固定参数；旧 `0.1.0` 状态可迁移加载并在 provenance 记录；固定电荷态光谱请求/响应升级为 `0.2.0`（兼容读取 `0.1.0`），详见 [docs/plasma_state_contract.md](docs/plasma_state_contract.md)、[ADR-0018](docs/decisions/ADR-0018-phase16b-plasma-state-v0.2-and-spectral-protocol.md) 与 [docs/interop/arspec_fixed_charge_state_spectrum_v0.2.md](docs/interop/arspec_fixed_charge_state_spectrum_v0.2.md)。
- **Phase 16C 映射**：`SCHEMA_VERSION` 保持 `0.2.0`，新增语义版本 `PLASMA_STATE_SEMANTICS_VERSION="0.2.0-unified-effective-lumped-neutral-inclusive"`（manifest 顶层与 `provenance["plasma_state_semantics"]`）：`species_totals_m3["Ar_total_neutral"]` 包含有效 `Ar*`，元素总量为中性（含有效池/已分辨能级子集）+电荷加权离子总量，已分辨能级子集（Cu）替代中性求和，金属总量为 Al/Cu 之和，且仅允许规范键；旧 v0.1/旧 v0.2 仅基态 Ar 总量迁移并记录 provenance，已声明统一语义但总量陈旧/不一致直接拒绝；周期性元数据 `pvdplasmatwin_periodicity_metadata 0.1.0` 存于 `provenance["periodicity"]`；Phase 16A 交接只读转换为统一 v0.2 状态；固定电荷态光谱请求/响应新增 `eedf` 协议段 `phase16c_v1` 与指纹字段；详见 [docs/plasma_state_contract.md](docs/plasma_state_contract.md) 与 [ADR-0019](docs/decisions/ADR-0019-phase16c-unified-plasma-state-eedf-fingerprints-periodicity.md)。
- **Phase 2 映射**：`electron_density_m3 = n_Ar+ + n_M+`；`zones[0].target_area_m2` 记录靶面积；模式 B provenance 记录 `I = e A_t (1+γ)Γ_t` 靶电流闭合、双速率数据集、合成靶闭合、`metal_spectra_or_cr_included=false`；无需提升 schema 版本。
- **Phase 3 映射**：时间分辨双区 `zones=[IR, bulk]`、`(n_times, n_zones)` 数组（如 201×2）、`Ar/Ar+/M/M+`、`electron_density=各离子之和`；`voltage_V/current_A` 两区广播；`absorbed_power_W` 为两区加热功率（和=`P_abs(t)`）；`eedf=None`（v0.1 每状态最多一个 EEDF，ADR-0005），schema 仍为 `0.1.0`。
- **Phase 7 映射**：`PlasmaState v0.1` schema 不变；真实数据状态通过本地 manifest 选择，状态 `applicability.data_credibility` 明确包含真实 rate_dataset 组件（evaluated/literature）与仍为合成的 `effective_closures` 组件（以及 IRM `waveform` origin），因此为 `mixed_synthetic_external_sources` 而非已验证物理状态；target 增加 `target_source_class`。`arspec_cr_request v0.1` 文件适配样例新增真实纯 Ar/Ar–Al DCMS/Ar–Al HiPIMS 状态（不改变 schema）。
- **Phase 6 映射**：`PlasmaState v0.1` schema 不变；状态 `applicability` 新增/补充 `data_credibility`（保守混合可信度）、`model_capability`（机器可读适用域/验证声明）、`physical_validation`（未验证/阻塞）、`uncertainty_status`，`provenance` 记录便携 manifest 引用、数据来源类/许可/哈希、电学一致性说明与余波外推标记；旧字段与 A/B/C 导出行为保持兼容（ADR-0008）。
- **Phase 5 映射**：Mode C 同化状态仍为 `PlasmaState v0.1`（`mode="C"`、schema `0.1.0`、`power_input="mode_C_assimilated_absorbed_power"`），`uncertainty` 给出 ne/Te/Al/Al+ 的 1σ 传播不确定度，观测/参数/协方差/秩/条件数/剖面/留出验证/代理/精修历史保存在 `provenance["mode_c_assimilation"]` 与 `applicability`（ADR-0007）；未新增 schema 字段。
- **Phase 4 映射**：耦合 `PlasmaState` 仍为 Phase 2 单区模式 B 状态（schema `0.1.0` 不变）；反应气体（N₂）分压、表面覆盖率、边界输入、表面反馈与迭代收敛信息保存在 `provenance["plasma_surface_coupling"]` 与 `applicability.surface_coupling` 以及 `CoupledPlasmaSurfaceResult` 中（ADR-0006）；v0.1 无 N/N₂ 物种字段。

完整字段、校验规则与版本演进见 [docs/plasma_state_contract.md](docs/plasma_state_contract.md)。

---

## 5. 路线图摘要

| 阶段 | 目标 | 状态 |
|---|---|---|
| Phase 0 | 改名归档、仓库规范、PlasmaState v0.1、CI 与协作规范 | 已完成 |
| Phase 1 | 纯 Ar 0D 全局模型 MVP（W1–W5） | **完成（W1–W5；合成/解析基准范围）** |
| Phase 2 | Ar–Al/Cu DCMS 与模式 B：金属溅射/电离、二次电子/能量闭合、DC V/I 约束、UQ 与电学不可辨识反例（金属 CR/光谱另立任务） | **完成（合成基准范围；G2 `PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`）** |
| Phase 3 | 双区 HiPIMS IRM、周期 V(t)/I(t) 波形、SEE 加热拆分、稀薄化/自溅射、周期稳态与时间分辨导出 | **完成（合成基准范围；G3 `PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`）** |
| Phase 4 | Ar–N₂–Al 反应溅射 Berg 迁移 + PlasmaState 双向耦合 + N₂ 降阶化学边界 | **完成（合成基准范围；G4 `PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`）** |
| Phase 5 | 模式 C 合成多观测同化、UQ/可辨识性、受限域代理 + 物理精修、Mode C 导出、仿真层工艺窗口优化 | **完成（合成基准范围；`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`）** |
| Phase 6 | 物理可信度与软件可用性收敛：数据资产/可信度、闭合审查、标准配置与 CSV 波形、统一工作台、ArSpec 文件适配、工程收口 | **完成（数值/软件范围；物理验证 BLOCKED；`PASS_FOR_NUMERICAL_AND_SOFTWARE_SCOPE_PHYSICAL_VALIDATION_BLOCKED`）** |
| Phase 16B | PlasmaState v0.2 加法契约与动态气体导出、固定电荷态光谱 v0.2 严格协议与混合 Ar–Al/Cu 背景、多时间点双区光谱流水线、批量编排/缓存/恢复、Workbench 六模块与 CLI/UI 一致性 | **完成（软件/协议范围；`PASS_FOR_SOFTWARE_AND_PROTOCOL_SCOPE_DEVICE_VALIDATION_BLOCKED`；contract_test 非物理，外部谱仅本地模型假设，器件级验证 BLOCKED）** |
| Phase 16C | 统一 PlasmaState v0.2/Phase 16A 交接语义与迁移、EEDF/双群严格消费协议、内容/代码/配置指纹与缓存失效、严格周期性元数据、四标准算例光谱流水线、Workbench 任务恢复/诊断图/导出增强、CI/可安装性/CLI/快速开始 | **完成（软件平台/合成基准范围；`PASS_FOR_SOFTWARE_PLATFORM_AND_SYNTHETIC_BENCHMARK_SCOPE_PHYSICAL_VALIDATION_BLOCKED`；公开标准算例 `contract_test` 非物理，本地真实交接仅域内子集物理谱，完整周期域外 BLOCKED，器件级验证 BLOCKED）** |

详细任务与闸门见 [docs/roadmap.md](docs/roadmap.md)。

### Phase 1 实测摘要（合成/解析基准范围）

- `python scripts/run_validation.py`：9/9 检查通过；生成 [results/phase1_report.md](results/phase1_report.md)、[results/validation_summary.json](results/validation_summary.json)、4 图、表与 4 个导出状态。
- 速率积分解析最大相对误差 `3.64e-5`；约化稳态（200 W）`ne=2.26933e17 m^-3`、`Te=2.749129 eV`；Ar* 池 `Te=1.985568 eV`、`n*=6.43805e15 m^-3`。
- 功率/气压扫描全部成功稳定；功率阶跃累计粒子/能量闭合 `9.05e-12`/`3.40e-12`，2 s 后相对 400 W 稳态偏差 `8.84e-11`；求解器敏感性最大 Te 相对误差 `1.75e-7`。
- 6 个合成有限域 + 5 项排除；G1 在合成/解析基准范围通过；真实 Ar 数据与真实装置验证未做。

### Phase 2 实测摘要（合成基准范围）

- `python scripts/run_phase2_validation.py`：8/8 检查通过，约 21 s；生成 [results/phase2_report.md](results/phase2_report.md)、[results/phase2_validation_summary.json](results/phase2_validation_summary.json)、4 张图、表与 3 个金属导出状态；G2 状态 `PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`。
- **稳态（模式 B，合成 Al/Cu）**：Al（-350 V, 2 A, η=0.7）`Te=2.4850 eV`、`ne=9.7394e17 m^-3`、金属离子份额 0.0853；Cu（-400 V, 3 A）`Te=2.4085 eV`、`ne=1.9538e18 m^-3`、份额 0.2194；粒子/金属/Ar 核/能量缩放闭合 `≤1.65e-16`，求解残差 `<1e-14`，均线性稳定。
- **模式 B 电学恒等式**：`P_abs=η|V|I` 与 `I=e A_t(1+γ)Γ_t` 相对误差 0；Al/Cu 电压扫描 300–500 V（2 A）全部成功稳定且在 Te∈[1,5] eV 合成适用域内。
- **瞬态闭合（Al，0.1 s BDF，初始扰动）**：最大相对闭合 `1.03e-9`，末态相对稳态最大偏差 `4.78e-7`。
- **UQ/可辨识性**：示例性合成 UQ 相对不确定度 ne=0.146、Te=0.0159；单个电学工况下 η_abs 与壁面损失面积尺度：Jacobian 秩 1、相关 −1.0、轮廓似然完全平坦（max Δcost `7.9e-27`）、1σ 区间上下无界；两对简并参数均精确复现电学观测但 Te 相差 0.350 eV、金属离子份额相差 0.0878。加入 Te 观测后恢复秩 2（条件数 35.3，仍弱约束）。
- **有限域**：6 个验证域 + 7 项明确排除（真实 Al/Cu 数据、真实装置验证、波形/HiPIMS、Ar* 池组合、金属弹性/激发/电荷交换、金属 CR/光谱、靶电流分解/鞘层几何）。

### Phase 3 实测摘要（合成基准范围）

- `python scripts/run_phase3_validation.py`：8/8 检查通过，约 17 s；生成 [results/phase3_report.md](results/phase3_report.md)、[results/phase3_validation_summary.json](results/phase3_validation_summary.json)、3 图、表与时间分辨双区导出状态；G3 状态 `PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`。
- **基线 Al 合成脉冲（周期 1 ms、脉冲 100 µs、V=-600 V、I_peak=10 A）**：20 周期收敛（最终周期最大对数状态变化 `5.32e-5`）；电子/Ar/金属/能量闭合 `7.75e-8 / 7.22e-9 / 3.08e-7 / 1.22e-7`；脉冲能量输入/损失 `0.093553 / 0.093553 J`（不平衡 `1.23e-7`）。
- **电学/SEE/加热拆分**：每脉冲电学能量 `0.4700 J`（离子靶 `0.3924 J`、SEE 鞘层 `0.0776 J`、等离子体势 0）；吸收加热 `0.09355 J`（占电学 0.199），SEE 加热 `0.05431 J`（占吸收 0.581）；波形/功率/靶电流恒等式相对误差 0。
- **物理签名**：IR Te 峰值 `3.128 eV`、bulk `2.908 eV`；IR ne 峰值 `1.582e19 m^-3`；IR 金属离子份额峰值 `0.341`（Phase 2 合成 DCMS Al 参考 `0.085`）；IR Ar 耗损 `0.208–0.513`；自溅射份额峰值 `0.381`；有效产额峰值 `1.340`。
- **低/基准/高功率趋势**：峰值 ne `4.65e18→1.58e19→2.63e19 m^-3`、IR 耗损 `0.260→0.513→0.639`、有效产额 `1.095→1.340→1.568`、吸收/SEE 每脉冲能量单调增加；金属离子份额 `0.286→0.341→0.326`、自溅射份额 `0.324→0.381→0.366` 在最高功率略非单调（如实报告模型局限）；与宽泛 HiPIMS 文献量级/趋势核对无矛盾（仅定性/量级，不作标定/真实验证）。
- **有限域**：6 域 + 8 排除；含显式余辉低 Te（低于 W1 合成适用域标记 1 eV）数值外推标记；真实波形/材料数据、真实装置验证、空间/PIC、反应溅射、金属 CR 等排除。

### Phase 4 实测摘要（合成基准范围）

- `python scripts/run_phase4_validation.py`：8/8 检查通过，约 9 s；生成 [results/phase4_report.md](results/phase4_report.md)、[results/phase4_validation_summary.json](results/phase4_validation_summary.json)、3 图、表与耦合导出状态；G4 状态 `PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`。
- **Legacy 回归（O₂ z=2）**：折叠/根/200 s 双向扫描与 legacy 金标准差 0；动态阶跃终态误差 0、累计守恒闭合 `2.17e-14`；3 参数反演与 legacy 估计最大相对差 `6.28e-7`，独立验证 RMSE/σ=0.9872（legacy 0.9872）；OES-only 实用秩 1、不可辨识、相关 −1、p*=0.006189 Pa、95% 区间完全无界。
- **合成 Ar–N₂–Al (AlN, z=1)**：Q_lower=0.6634、Q_upper=0.9499 sccm、迟滞宽度 0.2864 sccm；Q=0.80 sccm 三根 θ_t=0.300/0.726/0.946（稳定、非稳定、稳定）；抽速 7.5→30 L/s 窗口宽度 0.390→0.160 sccm；0.5 N₂/位点、N 原子消耗/释放平衡与分子平衡均 `<2e-16`。
- **双向耦合（Al 放电 V=-350 V, I=0.32 A, η=0.7, 靶 80 cm², Q_N2=0.80 sccm, low_p）**：4 次迭代收敛（残余 `5.43e-7`）；θ_t=0.270、θ_s=0.442（transition），p_RG=`1.142e-3 Pa`；金属产额反馈因子 0.760、SEE 反馈因子 0.919；放电 Te=2.505 eV、ne=`1.505e17 m^-3`、金属离子份额 0.0439；等离子体缩放闭合 `8.43e-17`、Berg 平衡 `3.21e-16`。
- **边界提取**：单区状态 rarefaction=1、离子通量重建=模型靶通量（<1e-9）；Phase 3 双区 201 点状态给出通量加权 E=589.8 eV、平均离子通量 `8.346e20 m^-2 s^-1`、有效稀薄化因子 0.621（0.48–0.80）；驱动 Berg 响应守恒 `<1e-12`。
- **有限域**：6 域 + 8 排除；N₂ 仅作分子反应气体，不解析 N/N₂⁺/N⁺、激发态、N₂ CR/光谱、空间/亚表面动力学；稳态耦合/脉冲平均边界；真实 Al–N₂ 参数与真实装置验证开放。

### Phase 5 实测摘要（合成基准范围）

- `python scripts/run_phase5_validation.py`：9/9 检查通过，约 30 s；生成 [results/phase5_report.md](results/phase5_report.md)、[results/phase5_validation_summary.json](results/phase5_validation_summary.json)、3 图、表与 Mode C 导出状态；状态 `PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`。
- **渐进融合**：电学单源 rank 1/3（cond inf、std NaN）、+Ar OES rank 2/3（cond inf）、+金属吸收 rank 3/3（cond 5.19；相对标准误 η 3.52%、壁面尺度 5.27%、产额尺度 4.31%）。
- **真值恢复与留出验证**：合成噪声训练（3 重复×3 通道=9 残差，seed 20261230）估计 `η=0.69387, wall_scale=0.99106, yield_scale=0.99766`，相对真值最大误差 0.89%、最大 |z|=0.25、reduced χ²=0.559；物理基线参数最大相对差 `2.8e-8`；6 个留出 DC 工况×3 通道=18 残差 RMSE/σ=1.137。
- **UQ/剖面**：参数 95% 线性区间均覆盖真值；全融合 η 95% 剖面区间 [0.6571,0.7214] 有界含真值；电学单源剖面平坦（max Δχ²=1.1e-16）无界；线性 vs 代理 MC 输出 1σ 比值 0.965–1.031；金属离子密度相对 σ≈5.8%。
- **代理误差/加速**：受限域 3D Chebyshev 响应面（27 物理节点）；独立内点最大相对误差 0.42%；单次前向加速 ~1.4×10³×（实测约 1379×，随计时波动）；仅拟合耗时 1.80 s vs 物理基线 6.95 s（约 3.9–4.1×）；含训练 6.07 s（约 1.1–1.2×，摊销拐点约 1.5 次反演）；最终参数/协方差/状态由物理模型精修/校验。
- **Mode C 导出**：`mode=C`、schema 0.1.0、不确定度 ne/Te/Al/Al+、完整 provenance，保存/回读一致；**工艺窗口优化**：合成 N₂/AlN Q 扫描最优 Q=0.9463 sccm（θ_t=0.464），化合物通量较基线提升 54.9%（仿真层，无真实设备/闭环）。
- **有限域**：6 域 + 8 排除（真实实验/OES 标定/设备、黑箱端到端代理、真实材料数据、全局/多目标优化、脉冲/N₂ 化学、金属 CR/ArSpecTwin、域外外推、schema 扩展）。

---

## 6. 参与开发

- 开始任何修改前请先读 [AGENTS.md](AGENTS.md) 与相关 ADR。
- 分支与 PR 流程见 [CONTRIBUTING.md](CONTRIBUTING.md)；PR 请附实际测试命令与输出。
- 禁止事项：引入 ArSpecTwin 运行期依赖、把 `legacy/` 当新主线运行时依赖、提交受限原始数据、把合成/示例结果或合成 OES 标定表述为真实实验/真实测量/真实装置验证、把合成 Al/Cu/N₂ 参数、波形或代理当作真实材料常数/实验波形/端到端黑箱、连接真实设备或做闭环控制。

## 7. 许可

本项目代码采用 **MIT License**（`LICENSE` 文件；版权 2026 PVDPlasmaTwin contributors；所有者于 2026-12-30 确认）。该许可仅覆盖仓库原创代码与自制合成基准资产，**不覆盖**本地受限第三方数据（LXCat Puech、NIFS/IEEJ、NIFS ALADDIN 等，raw 不入库）及第三方文献/数据（如 CC BY 4.0 文献靶拟合需保留归属）。详见 [docs/license_review.md](docs/license_review.md)、[THIRD_PARTY_DATA.md](THIRD_PARTY_DATA.md) 与 [docs/data_provenance.md](docs/data_provenance.md)。
