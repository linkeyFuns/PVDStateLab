# AGENTS.md — PVDPlasmaTwin 多 Agent 协作规范

本文件对所有在本仓库工作的 Agent 与开发者具有约束力。开始任务前必须先读本文件、[docs/architecture.md](docs/architecture.md)、[docs/roadmap.md](docs/roadmap.md) 与 [docs/plasma_state_contract.md](docs/plasma_state_contract.md)。若用户当次指令与本文件冲突，以用户当次指令为准，并在交付说明中记录偏差。

## 1. 项目当前状态与硬边界

- 仓库：`PVDPlasmaTwin`（由 `PVDStateLab` 改名而来；旧快照在 `legacy/pvdstatelab/`，标签 `pvdstatelab-v0.1.0`）。
- 当前阶段：**Phase 0–16C 已交付（Phase 16A 集成 PVD 物理引擎：动态中性气体与 Ar*/Penning/双群扩展完整周期收敛、独立气体能量账本与消融、真实 Cu Case I 1.0× 全周期库存归一化守恒与 99.898% IR Ar 耗尽定量归因（模型范围）、双群热电子严格边界与群分辨速率回写主网络、36 工况扩展扫描/兼容热启动/指纹检查点（33 完成：Al 16 stable_maintained；Cu 17 全部有效域外保留密集证据；3 数值失败显式保留；无 Cu 有效域稳定锚点，阈值未放宽）、Ar* BEB 理论层与本地受限分层、B 线只读周期状态交接；Phase 16C 科学计算内核收口：修复最终密集分辨周期状态变化超容差仍标收敛并严格复验 Al 六配置（含负向控制）、真实 Cu Case I 动态气体/Ar*/Penning/双群逐项与全耦合消融（`two_group` 80 周期预算耗尽 `final_resolved_state_change_exceeds_tolerance` 显式保留，`all` 38 周期严格收敛）、双群密度加权速率恒等式（≤1.53e-13）与 Al/Cu 严格解密集守恒/气体账本/速率有效域审计及 BDF/Radau 容差/输出网格敏感性探索、PlasmaState v0.2 语义统一与真实 Cu/Al 周期状态交付、Anderson gas 固定点加速严格对照（Al 未加速钉住慢模态 1128 周期 637.66 s → 14 周期 5.05 s，最终状态对数差 1.91e-4，观测量最大相对差 1.91e-4；另报告原 WP1 慢模态约 1.9% 偏移诊断）、五类基准算例与数据分层（本地扫描 14 可用源，缺失 evaluated Ar* 猝灭/Penning、Cu 高能级跃迁与完整 Al 分辨网络仍 BLOCKED）；Phase 16C gate `PARTIAL_PASS_SCIENTIFIC_KERNEL_WITH_EXPLICIT_BLOCKED_DATA_AND_DEVICE_GAPS`（12 PASS/0 FAIL/1 BLOCKED）；evaluated 数据缺口与器件级验证保持 BLOCKED，published-fit 全周期 Cu 仍未建立；Phase 0–6 数值/软件与合成基准；Phase 7 模块级真实物理数据/独立基准；Phase 8 物理一致性修复、ADF04 Al/Cu 激发、实验 Cu SEE 锚点与文献 HiPIMS 代理基准；Phase 9–10 可信度/电流闭合/Cu 约化网络/功率沉积/求解稳定性；Phase 11 维持可信度整改、余辉/重燃、离线 Cu 亚稳态动态耦合与碰撞网络审计、v0.4 严格同时间文献协议与 ArSpec 可信度传播；严格同时间文献 Al/Cu 均 NOT_MATCHED；Phase 14 放电物理闭合/有效工况域/跨仓库光谱联动（真实 Case I 1.0× 与 WP4 全周期图仍 BLOCKED）；Phase 15 关闭 Phase 14 审查缺陷、真实 Cu Case I 0.15→1.0 连续延拓与严格目标全周期守恒（low-Te 截面扩展模型范围，published-fit 仍未建立）、纯 Ar 固定电荷态 Ar I/Ar II 光谱闭环、主 IRM 可选中性气体/Ar*+Penning/双群电子、24 组自适应有效工况域（2 个物理有效可靠 Al 锚点/4 个数值可靠锚点，10 组数值失败显式保留），多物种固定态/evaluated Ar*/Cu 高激发态/Al 分辨数据与器件级物理验证仍 BLOCKED，未声称真实装置验证）；无下一阶段自动启动，真实器件验证与后续扩展需用户另行确认**。Phase 6 完成数据需求/来源分类（六类 source_class + 保守混合可信度）、物理闭合审查与机器可读模型能力声明、标准化设备/工况配置与 CSV 波形导入、显式外部速率/靶参数选择、统一 Streamlit 科研工作台、ArSpecTwin 独立文件适配规范、工程收口（软件版本 0.2.0；`PlasmaState v0.1` schema 不变，ADR-0008）。验证脚本 `scripts/run_validation.py`、`run_phase2_validation.py`、`run_phase3_validation.py`、`run_phase4_validation.py`、`run_phase5_validation.py`、`run_phase6_validation.py`、结果 `results/`、CLI 均已交付。开放项：真实 Ar/Al/Cu 数据、真实靶/表面参数、真实 OES 标定、真实 HiPIMS 波形/装置验证、独立文献基准、详细 N₂ 化学、脉冲分辨表面耦合与脉冲/反应溅射 Mode C 同化；内置速率/靶/波形/表面参数与观测均为合成基准；项目代码许可证已由所有者于 2026-12-30 确认为 MIT（`LICENSE`；第三方数据边界见 `THIRD_PARTY_DATA.md`）。
- **Phase 1 独立开发**：不得在依赖、代码、测试、CI 中引入、导入或调用 ArSpecTwin。状态导出仅按 `PlasmaState` 契约文件进行；未来跨项目协作另立任务。
- **Phase 1 范围**：纯 Ar 0D 全局模型；物种 `Ar / Ar+ / e`，Maxwell EEDF；`Ar*` 仅作为可选的、`effective_lumped=true` 的有效池。
- **Phase 2 范围（已授权）**：Ar–Al/Cu 0D DCMS 全局模型（`Ar/Ar+/M/M+/e`）、金属电离能量损失、靶通量/溅射/二次电子有效闭合、模式 B DC 平均 `V/I → P_abs=η_abs|V|I` 与 `I=e A_t(1+γ)Γ_t`、UQ/可辨识性工具与电学单源不可辨识反例、PlasmaState 金属导出、CLI 金属命令。
- **Phase 11 范围（已授权，2027-01-01 用户提交 Phase 10 详细审查与 Phase 11 开发任务）**：Phase 11.1 可信度整改（Cu 速率有效域修正为发表 1–7 eV、供流比维持判据覆盖 imposed/bohm_limited、SEE 诊断采样对齐、v0.4 严格同时间文献协议、CLI/DeviceConfig/Workbench 同步闭合与功率沉积模式）；Phase 11.2 余辉/重燃诊断与周期不能维持的定量粒子预算；Phase 11.3 离线单向动态 Cu(2D5,2D3,2P) 亚稳态周期耦合、碰撞网络覆盖审计（Cu/Al 弹性/电荷交换/亚稳态与 Ar* 猝灭缺口显式、不伪造速率）；Phase 11.4 严格同时间文献基准（Al/Cu NOT_MATCHED 如实保留）；Phase 11.5 PlasmaState→ArSpec 可信度标志传播（`device_validation_eligible=False`，不引入 ArSpecTwin 运行时依赖）。不新增靶材/放电类型/大功能；不调整密度下限或加热系数制造收敛；器件级验证保持 BLOCKED。
- **Phase 12 范围（已授权，2027-01-02 用户提交 Phase 12 任务）**：以 37c42b4 为基线、独立分支推进 WP0 审查整改（Cu 绝对布居守恒/功率单位/v0.5 Cu+/Ar+ 派生比值口径）、WP1 碰撞网络与理论弹性/Fig.1 能损残差/低温 ALADDIN 审计、WP2 通量加权靶损失/predicted 模式接口/resolved Cu 反耦合能级（2D 动态、2P QSS、Ar+ CT）、WP3 单区/两区/分辨对照与周期收敛、WP4 三案例 PlasmaState→OES 与 ArSpecTwin 消费端阻塞探测、WP5 双容差/守恒/证据哈希。不新增靶材/放电类型、不修改 ArSpecTwin、不调入密度下限/加热系数、不伪造数据或收敛；显式低温截面扩展模型范围内建立 0.15× resolved 全周期可信算例，严格 published-fit 全周期可信仍未建立、文献 NOT_MATCHED 与真实 Case I 供流受限如实保留；器件级验证保持 BLOCKED；未经负责人批准不合并 PR。
- **Phase 13 范围（已授权，2027-01-02 用户提交 Phase 13 审查与计划）**：WP0 六项审查整改（Cu 基态字段契约、同时间实际时间校验、证据相对路径、电流/功率导出口径、三级通道审计/legacy stepwise 修正、CI 纳入 Phase11–13）；WP1 真正 5 态单区 IRM、电压/电流控制与串联电阻预测电流电路算例（真实 Case I resolved 全周期失败如实保留）；WP2 Ar 稀化/输运消融归因（未伪造标定系数）；WP3 通道审计与显式阻塞（Ar* 动态池/在线 Penning、Cu 高激发态、Al 分辨能级、高能电子群未实现）；WP4 162 组参数扫描/相图/敏感性/非维持区域；WP5 PlasmaState→ArSpec 请求与消费端探测（未修改 ArSpecTwin，消费端 BLOCKED）。不伪造数据/收敛、不降低门禁、器件级验证保持 BLOCKED；未经负责人批准不合并 PR。
- **Phase 14 范围（已授权，2027-01-02 用户提交 Phase 13 审查与 Phase 14 计划）**：WP0 修复 Phase 13 遗留审查问题（电路有界求解/残差、Penning 审计、失败分类、Workbench 同步）并按顺序合并 PR #6→#7→#8；WP1 真实 Cu Case I 分辨能级多方法/连续延拓诊断与稳定外电路求解；WP2 有粒子/能量守恒约束的中性气体稀化候选模型（未校准系数显式标注）；WP3 Ar* 有效池+在线 Penning、冷热双电子群方程，Cu 高激发态/Al 分辨网络/evaluated Ar* 数据缺口保持 BLOCKED；WP4 24 组代表性全周期五类有效工况图；WP5 PVD 工况到 ArSpecTwin Ar I/Ar II 理论光谱实际计算与多物种固定电荷态消费端边界（只读调用 ArSpecTwin CLI，不修改 ArSpecTwin 仓库，完整受限谱仅存 data_local/phase14/）。不伪造数据/收敛、不降低门禁、器件级验证保持 BLOCKED；未经负责人批准不合并 PR。
- **Phase 15 范围（已授权，2027-01-02 用户提交 Phase 14 审查与 Phase 15 任务）**：关闭 Phase 14 审查缺陷（固定电荷态输出保持输入 Ar I/Ar II 粒子数与准中性、光谱验收逐物种精确校验、反向输运按流向选取上游给体温度、点火维持分类优先级、WP4 自适应预算/checkpoint 恢复）；WP1 真实 Cu Case I 15%→100% 连续延拓、刚性容差阶梯与全周期粒子/能量守恒报告；WP2 只读 ArSpecTwin 固定电荷态光谱闭环（`arspec_fixed_charge_state_spectrum 0.1.0`、`scripts/arspec_fixed_charge_state_consumer.py`、`validate_spectral_charge_state_consistency`；不修改 ArSpecTwin、无运行期依赖）；WP3 主 IRM 可选扩展态（守恒动态中性气体、动态 Ar*+在线 Penning、不重复计数双群电子；扩展态不写入 PlasmaState schema）；WP4 4 锚点 + 最近数值收敛锚点热启动 + 自适应 15/30/60 周期 + checkpoint 的 24 组有效工况域与三轴分离；WP5 CLI/Workbench/能力清单/证据同步及 synthetic 与本地真实数据分层。不伪造数据/速率/收敛、不降低密度/Te 下限或加热系数、不降低门禁；多物种固定态、evaluated Ar*、Cu 高激发态/Al 分辨数据与器件级验证保持 BLOCKED；完整受限谱/checkpoint 仅存 data_local/phase15/；未经负责人批准不合并 PR。
- **Phase 16A 范围（已授权，2027-01-02 用户提交 Phase 16A 任务）**：以已合并 main 的 Phase 15 提交 3a0c5f0 为基线，独立 worktree 与 `feat/phase16a-physics` 分支推进 Integrated PVD Physics Engine：WP1 将动态中性气体与 Ar*/Penning 扩展逐项/联合纳入完整周期求解并做独立能量账本与消融对照；WP2 完整目标电流 Cu Case I 99.898% Ar 耗尽定量归因（按库存归一化守恒，不改门槛/参数掩盖异常）；WP3 双群电子热能有界求解坐标修复与群分辨碰撞速率回写主网络；WP4 按靶材/模型兼容热启动的 36 组扩展扫参、Cu 有效域锚点或精确失败证据与 `pvdplasmatwin_phase16a_operating_checkpoint 0.2.0` 检查点；WP5 内容寻址完整模型/波形/配置/数据字节/版本指纹防止陈旧结果；WP6 Ar*/Cu 高能级/Al 分辨数据补充（理论层公开分层、本地受限清单仅 `data_local/phase16a/`、缺失项显式 BLOCKED）；WP7 向 B 线只读交接真实周期状态与动态扩展变量并协商共享契约（不修改 B 线应用界面/ArSpecTwin、无运行期依赖）。不伪造数据/速率/收敛、不降低门禁或密度/Te 下限、`PlasmaState v0.1` schema 不变、器件级验证保持 BLOCKED；公开结果不含受限原始数据或本机绝对路径；未经负责人批准不合并 PR。
- **Phase 16C 范围（已授权，2027-01-02 用户提交 Phase 16C Physics 任务）**：基于 Phase 16A PR #12 最新分支，独立 worktree/分支 `feat/phase16c-physics` 推进科学计算内核收口与集成里程碑：WP1 修复最终密集分辨周期状态变化超过周期容差仍被标记收敛的问题，严格复验六种基准耦合配置并加负向控制；WP2 真实 Cu Case I 动态气体/Ar*/Penning/双群电子逐项及完整耦合消融、守恒数据与失败诊断；WP3 冷热电子反应速率、能量交换、粒子/能量守恒与速率有效域全面审计及时间步长/容差/方法敏感性探索；WP4 与 B 线统一 `PlasmaState v0.2` 物种、动态气体、电子群、能级子集与可信度字段语义并交付标准化真实周期状态；WP5 探索慢中性气体周期固定点加速并与既有求解器严格对照（默认 `acceleration="none"`）；WP6 完善纯 Ar、Ar–Al DCMS、Ar–Cu DCMS、Ar–Al HiPIMS、Ar–Cu HiPIMS 五类基准算例，继续核对本地受限数据并保持 evaluated/literature/theoretical/synthetic 分层。不修改 B 线界面 `app/unified_workbench.py` 与 B 线 worktree、不修改 ArSpecTwin 或引入运行期依赖、不修改 `legacy/`；不伪造数据/速率/收敛、不放宽验收或降低密度/Te 下限；`device_validation_eligible=false`、`published_fit_scope_claimed=false`（适用处），evaluated 数据缺口与器件级验证保持 BLOCKED；公开证据不含受限原始数据或本机绝对路径；未经负责人批准不合并 PR。
- **Phase 16C 状态（2027-01-02 收尾）**：`PARTIAL_PASS_SCIENTIFIC_KERNEL_WITH_EXPLICIT_BLOCKED_DATA_AND_DEVICE_GAPS`（12 PASS / 0 FAIL / 1 BLOCKED：`P16C-WP6-EVALUATED-DATA-GAPS-01`）；WP1 严格门禁与 Al 六配置、WP2 Cu Case I 消融/守恒/失败诊断、WP3 双群速率/守恒/有效域/敏感性、WP4 PlasmaState v0.2 真实周期状态、WP5 Anderson gas 固定点加速严格对照、WP6 五类基准与数据分层、证据路径检查通过；`two_group` Cu Strict 失败与 WP3 探索性运行时警告如实记录，未放宽门禁、未伪造数据/收敛；详见 `docs/validation_phase16c.md`、`docs/decisions/ADR-0019-phase16c-kernel-closure-strict-gate-and-v02-state.md` 与 `results/phase16c/phase16c_report.md`。
- **Phase 10 范围（已授权，2026-12-31 用户提交 Phase 9 审查与 Phase 10 开发任务）**：重构电流闭合（默认 `imposed` 保持回归；新增 `bohm_limited` 以 Bohm 供给限制靶流并记录 current-limited/维持比/非物理事件）；本地摄取 Gudmundsson 2022 Cu Table 1 低激发/电离/逐级电离与 Bogaerts 1998 能级方案（ADF04 保留对照；Eq.3 公式复核；不伪造不可得 Freund/Zatsarinny/Shorifuddoza 原表）；两通道功率沉积（`two_channel` 与 `simplified` 对照，参数保持有效/未标定）；求解器事件检测/失败前状态快照/真实连续延拓；Raadu 2011 Al 与 Gudmundsson 2022 Cu Case I 文献工况对照（真实几何/条件/数字化波形；未解析参数/映射假设显式；不声称器件验证）；Ar* 需求拆分（电离 vs 猝灭，总计 28 项）；Cu+→Cu SEE≈0 显式对照选项。沿用数据许可边界：本地受限 PDF/提取表/数字化波形不入公开仓库。
- **Phase 9 范围（已授权，2026-12-31 用户提交 Phase 8 审查与 Phase 9 开发任务）**：修复低电压功率闭合（外部电源/等离子体势内部交换分离，`0≤P_abs≤P_elec`）；独立 ε_c 基准并审计 Cu 缺失低能级/弹性；实际 Cu-HiPIMS 周期求解失败/初值/方法/连续延拓诊断（不硬编码、不回退旧数据掩盖）；BEB 理论 Ar* 逐级电离（猝灭仍显式假设）；本地数字化 Marcak Al SEE（AIP 版权，不入公开仓库）；SEE 入射离子种类与自离子假设标记；统一数据 current_status/history；文献条件尝试与未解析几何/波形显式记录。
- **Phase 8 范围（已授权，2026-12-31 用户提交 Phase 7 审查与 Phase 8 开发任务）**：修复对地参考电势符号与 IRM 功率恒等式（`E_i=V_p−V_target`；−350 V/+20 V→370 eV）；统计极值比/相对差语义；OPEN-ADAS ADF04 Al I/Cu I 激发仅本地摄取（`maxwellian_table` 路径）进入能量平衡；CC BY 4.0 Cu 实验 Ar+ SEE 锚点；文献 HiPIMS 代理基准（Raadu 2011/Gudmundsson 2022，显式假设，非完整波形/实验验证）；不修改 ArSpecTwin、不提交 OPEN-ADAS raw、不伪造 Al SEE/Ar* 速率/波形。
- **Phase 7 范围（已授权，2026-12-30 用户下达 Phase 7 任务）**：Task 0 Phase 6 收口（origin/source_class 一致性、波形/有效闭合可信度、非零 Vp/极性测试、CLI/config/UI/导出源一致）；Task 1 本地受限真实数据接入（LXCat Puech、NIFS/IEEJ、NIFS ALADDIN Ar I/II 与 Al/Cu 电离；raw 不入公开仓库）与 CC BY 4.0 文献靶拟合；Task 2 模块级独立基准（速率积分、纯 Ar、Ar–Al/Cu DCMS、HiPIMS/开放文献范围、独立 Berg 程序）；Task 3 HiPIMS 低 Te 有效域、多工况扫描、闭合不确定度、初始态/周期残差、Bohm 电流诊断分布；Task 4 ArSpec 真实状态文件闭环。不得把模块级/合成结果宣称器件验证；不得提交受限 raw 数据；不得修改 ArSpecTwin 或引入运行期依赖；不新增 PIC-MCC/复杂 CR/黑箱 ML。
- **Phase 6 范围（已授权，2026-12-30 用户下达 Phase 6 任务）**：数据需求登记/来源分类与混合可信度；物理闭合审查与模型能力声明；标准设备/工况配置与 CSV 波形导入（单位/极性/周期/插值/异常值/重采样）；显式外部速率/靶 manifest 选择与受限本地闸门；统一 Streamlit 科研工作台（调用真实后端）；ArSpec CR 文件适配规范（无运行期依赖/不修改 ArSpecTwin；`Ar*` 不得映射为真实能级）；数值与物理验证分离，物理验证 BLOCKED；工程/文档/CI/版本收口与许可证建议（不擅自添加 LICENSE）。**不得**在本阶段伪造来源/文献/许可、把合成占位数据当真实数据、声称真实物理验证、引入 PIC-MCC/详细 N₂ 或金属 CR、或修改 ArSpecTwin/legacy。
- **Phase 5 范围（已授权，2026-12-30 用户回复“继续”）**：模式 C 多观测数据同化（合成电学电流诊断 + Ar OES 代理 + 金属吸收/密度；参数 `[eta_abs, wall_loss_area_scale, sputter_yield_ref_scale]`）、渐进融合与不可辨识报告（秩亏 NaN/inf、平坦剖面）、有界 NLS/轮廓似然/协方差/Monte Carlo UQ、合成真值恢复与留出 DC 工况验证、受限参数盒 Chebyshev 响应面（仅搜索/剖面加速 + 物理精修/校验，**禁止端到端黑箱“工艺→Te/ne”模型**）、Mode C PlasmaState v0.1 导出（`mode="C"`、uncertainty、provenance，schema 不变，ADR-0007）、仿真层 N₂ 工艺窗口优化。**不得**在 Phase 5 引入真实 OES 标定/真实实验数据/真实设备连接或闭环控制、详细 N₂/金属 CR 光谱、脉冲/时间分辨模式 C 同化、ArSpecTwin 耦合，除非用户明确批准另行任务。
- **Phase 4 范围（已授权，2026-12-30 用户回复“开始”）**：Berg 反应溅射表面模块从 legacy 迁入 `surface/`（三态 `[p, θ_t, θ_s]`、解析 Jacobian、稳态分支/折叠/根/稳定性、动态/扫描、6 态守恒预算、合成观测/有界 NLS/轮廓似然/留出验证/OES-only 基准）；默认合成 Ar–N₂–Al (AlN, z=1, 0.5 N₂/位点) 案例，legacy O₂ z=2 仅回归；PlasmaState 提供离子通量/能量/IR-bulk 稀薄化，表面反馈 `metal_yield_factor`/`see_yield_factor` 到放电靶产额与 SEE；稳态双向耦合迭代与守恒；`PlasmaState v0.1` schema 不变（N₂/覆盖率/反馈存于耦合 provenance/结果，ADR-0006）。**不得**在 Phase 4 引入真实 Al–N₂ 数据/真实装置验证、N/N₂⁺ 详细等离子体化学/振动激发态、N₂ CR/光谱、空间/亚表面表面动力学、脉冲分辨表面覆盖耦合、Phase 5 数据同化、金属 CR/光谱或 ArSpecTwin 耦合，除非用户明确批准进入后续阶段。
- **Phase 3 范围（已授权，2026-12-30 用户回复“开始”）**：双区 0D 还原 HiPIMS IRM（IR/bulk，每区 `Ar/Ar+/M/M+/e` 五态）、周期 `V(t)/I(t)` 波形、显式 SEE 鞘层加热拆分、气体稀薄化有效闭合、自溅射有效产额、周期稳态求解与闭合、时间分辨双区 PlasmaState 导出（`eedf=None`，schema v0.1 不变，ADR-0005）、CLI `hipims-periodic`、验证/文献量级趋势核对（定性/量级，合成基准）。**不得**在 Phase 3 引入空间分辨/PIC/磁控几何、第一性原理气体加热/膨胀、反应溅射 Berg/Ar–N₂（Phase 4）、金属 CR/光谱或 ArSpecTwin 耦合，除非用户明确批准进入后续阶段。
- **金属光谱另立任务**：Al/Cu 金属 CR/光谱不在当前仓库范围。
- **不修改 `legacy/`**：除非任务明确要求维护归档；新主线不得 import `legacy` 或 `pvdstatelab`。
- **不做真实设备控制/连接**；合成数据与文献数据验证不得表述为真实实验验证。

## 2. 必须遵守的工程与物理规则

1. **单位**：核心内部统一 SI；`electron_temperature_eV`、`mean_electron_energy_eV`、EEDF 能量用 eV，`gas_temperature_K` 用 K；界面/文件边界必须显式换算并写清单。禁止隐式单位混用（如 cm⁻³、mTorr、cm²/s 直接进核心）。
2. **规范物种 ID**：只使用 `pvdplasmatwin.state.species` 注册表（`Ar, Ar+, Ar*, Al, Al+, Cu, Cu+`）。别名仅允许出现在显式 import/export 映射处；`Ar*` 不得传给任何光谱/CR 模块当作真实能级。
3. **数据与参数来源**：禁止伪造材料常数；每个参数/速率/截面记录来源、版本、适用域、许可与哈希。区分 `synthetic` / `literature` / `experimental`。受限数据（例如 LXCat Puech/NGFSRDW、McElroy、OPEN-ADAS 等按各自条款）不得进入公开仓库；放 `data_local/` 或通过本地摄取脚本加载，manifest 入库。
4. **守恒与验收优先**：每个物理模型必须有粒子守恒、能量守恒、准中性/边界检查、非负/有界检查、稳态–瞬态一致性、求解器容差与步长敏感性；新增模型必须附带可复跑验证脚本或测试。数值验证仅证明实现与方法，不夸大为实验验证。
5. **可辨识性**：涉及反演时，必须给出估计值与不确定度；参数简并/不可辨识时必须明确报告，不得输出伪唯一解。
6. **接口契约**：`src/pvdplasmatwin/state/` 是共享契约层。修改字段、单位、语义、默认值、序列化格式必须：
   - 更新 `docs/plasma_state_contract.md`；
   - 递增 `SCHEMA_VERSION`（语义化版本）并保留加载旧版本的迁移策略；
   - 新增/修改 ADR 与契约测试；
   - 在 PR 中显式标注影响范围。
7. **依赖方向**：`state/` 只依赖 numpy；`discharge/` 可依赖 `state/`；`visualization/` 只读结果；`app/`、`cli.py` 做编排。核心物理模块不得依赖 Streamlit、FastAPI 或 ArSpecTwin。
8. **禁止提交**：`.venv/`、缓存、密钥/令牌、`data_local/`、原始受限数据、本机绝对路径、未经来源核验的常数表。

## 3. 目录与写入范围

| 目录/文件 | 用途 | 协作规则 |
|---|---|---|
| `src/pvdplasmatwin/state/` | PlasmaState 契约、物种、EEDF、I/O | **共享契约文件**；修改前检查其他分支/任务；必须更新契约文档与测试 |
| `src/pvdplasmatwin/discharge/` | Phase 1 纯 Ar、Phase 2 Ar–金属 DCMS、Phase 3 双区 HiPIMS IRM/周期求解器 | 一个任务只动自己声明的子模块；既有阶段接口保持兼容 |
| `src/pvdplasmatwin/inference/` | Phase 2 有界 NLS/可辨识性/轮廓似然/局部 UQ/电学反例；Phase 5 模式 C 同化、Chebyshev 代理、工艺窗口优化 | 不伪造可辨识结论；秩亏显式报告；代理仅受限域搜索加速且必须物理精修/校验，禁止端到端黑箱 |
| `src/pvdplasmatwin/data/` | 速率/靶参数资产、manifest/哈希/许可、本地摄取 | 合成资产必须显式 `origin=synthetic`；真实数据仅本地/显式来源 |
| `src/pvdplasmatwin/surface/` | Phase 4 Berg 反应溅射、稳态/动态/扫描、反演与 PlasmaState 双向耦合 | 共享接口/契约改动需 ADR；legacy 回归用金标准 JSON，不 import legacy |
| `src/pvdplasmatwin/visualization/`、`app/` | 只读结果/薄编排 | 核心物理模块不得依赖 Streamlit；Phase 2/3 界面非 G2/G3 必需 |
| `tests/` | 自动测试 | 与代码改动同 PR 提交；不得删除既有有效测试来“通过” |
| `docs/decisions/` | ADR | 契约/边界/架构决策必须记录 |
| `docs/roadmap.md`、`docs/architecture.md`、`AGENTS.md`、`README.md`、`pyproject.toml`、`.github/` | 共享治理文件 | 修改需在任务说明/PR 中列出原因；不要顺手格式化 |
| `legacy/` | 归档 | 只读；除明确归档修复任务外不修改 |
| `data_local/` | 本地受限数据 | 已 gitignore；不得强制加入版本库 |

**写入纪律**：

- 只修改任务声明范围内的文件；需要跨范围改动时先说明。
- 发现工作区有他人未提交改动时，**不要覆盖、回退、stash 或提交他人的文件**；只 `git add` 自己改的文件。
- 不使用 `git add -A` / `git add .`；不 `commit --amend` 已发布提交；不 `push --force`；不修改 git 配置；不推送/合并远程，除非用户明确要求。
- 每个独立任务使用独立分支：`feat/<phase>-<topic>`、`fix/<topic>`、`docs/<topic>`、`chore/<topic>`。

## 4. 任务工作流（Agent 必须按此执行）

1. **读上下文**：本文件 → 阶段路线图 → 架构 → 相关源码/测试/ADR。
2. **声明范围**：在开工说明或分支/提交信息中写清阶段、目标、允许修改的目录、明确不做什么。
3. **小步实现**：一个可验收纵切；不顺手重构无关代码，不新开全面架构调整。
4. **验证**：运行 `python -m pytest -q`；若涉及契约，运行 `python -m pvdplasmatwin.cli validate-state` 或相应契约测试；记录实际命令与关键数值。不能验证的部分明确写出原因。
5. **文档**：新增/修改模型需要方程、单位、参数来源、适用域/未闭合项；新增契约字段需要契约文档 + ADR + schema 版本。
6. **交付/交接**：按下方格式报告；不要声称未运行或未通过的检查已通过。

### 交接报告格式

```text
阶段/范围：
改动文件：
实现内容：
验证命令与实际结果：
已知局限 / 未闭合项：
需要其他 Agent 或用户确认的事项：
```

## 5. 阶段闸门（未通过不得越级）

- **G0 → Phase 1**：仓库结构/CI 通过；PlasmaState v0.1 契约测试通过；无 ArSpecTwin 依赖；受限数据未入库。
- **G1 → Phase 2**：纯 Ar 全局模型粒子/能量闭合、稳态–瞬态一致性、求解器敏感性、速率系数核对、有限域登记、CLI/最小 UI 与文档完成（阈值见 `docs/validation.md`）。
- **G2 → Phase 3**：Ar–Al/Cu 粒子/能量闭合、模式 B 电学能量一致性、UQ 与电学单源不可辨识反例、有限域表完成。**状态：在合成基准范围内通过（`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`）**；证据 `scripts/run_phase2_validation.py` 8/8、`results/phase2_report.md`、`docs/validation_phase2.md`。真实 Al/Cu 数据、真实装置验证仍开放；**Phase 3 需用户明确启动**。
- **G3 → Phase 4**：IRM 周期收敛、脉冲能量闭合、已发表工况趋势/量级核对完成；时间分辨 PlasmaState 契约/ADR（ADR-0005 复用 v0.1、`eedf=None` 完成）。**状态：在合成基准范围内通过（`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`）**；证据 `scripts/run_phase3_validation.py` 8/8、`results/phase3_report.md`、`docs/validation_phase3.md`。真实 HiPIMS 波形/数据、真实装置验证、有效闭合标定与余辉低 Te 外推仍开放；Phase 4 已在用户确认后完成（见下方 Phase 4 任务清单与 G4 状态）；Phase 5 已完成（见下方 Phase 5 任务清单），无下一阶段自动启动。
- **G4 → Phase 5**：反应溅射 Berg 耦合回归通过、Ar–N₂ 降阶化学来源与边界清晰。**状态：在合成基准范围内通过（`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`）**；证据 `scripts/run_phase4_validation.py` 8/8、`results/phase4_report.md`、`docs/validation_phase4.md`。真实 Al–N₂ 数据、真实装置验证、脉冲分辨表面耦合、详细 N₂ 化学仍开放；Phase 5 已在用户确认后完成。
- **Phase 5 验收（主线收口，无 G6）**：模式 C 合成多观测同化、渐进融合/不可辨识报告、UQ、合成真值恢复与留出工况验证、受限域代理误差-加速证据与物理精修、Mode C PlasmaState 导出与仿真层工艺优化。**状态：`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`**；证据 `scripts/run_phase5_validation.py` 9/9、`results/phase5_report.md`、`docs/validation_phase5.md`。真实数据/装置验证与后续扩展需另行确认。
- **Phase 6 验收（数据可信度与软件可用性；无物理验证通过声明）**：W6.1–W6.6（数据需求/可信度、闭合审查/能力声明、标准化配置与 CSV 波形、统一工作台、ArSpec 文件适配、工程收口）。**状态：`PASS_FOR_NUMERICAL_AND_SOFTWARE_SCOPE_PHYSICAL_VALIDATION_BLOCKED`**（数值/软件范围通过；物理验证 BLOCKED）；证据 `scripts/run_phase6_validation.py` 9/9、`results/phase6_report.md`、`docs/validation_phase6.md`、`tables/validation_regimes.json`、`tables/literature_benchmark_status.json`。真实数据/独立物理验证/Phase 7 需用户另行确认。

## 6. 当前任务清单（供派发）

- [x] 任务 1（W1）：速率数据 manifest/哈希/许可、本地 `data_local/` 摄取、Maxwell EEDF 积分器、内置合成 Ar 基准与 CLI `rates/ingest-rates`。详见 `docs/rate_data.md`。
- [x] 任务 2（W2）：纯 Ar 0D 全局模型核心（粒子/能量/中性平衡、壁面损失、功率换算、可选集总 Ar*、半解析 Jacobian、逐点守恒诊断），消费 W1 `RateDataset`。详见 `docs/global_model.md`。
- [x] 任务 3（W3）：稳态/瞬态求解器（对数状态稳态、累计守恒追踪瞬态、线性稳定性）、功率/气压稳态扫描、稳态–瞬态一致性与求解器容差/步长敏感性测试。详见 `docs/solver.md`。
- [x] 任务 4（W4）：`PlasmaState` 导出（模式 A/B）、CLI 稳态/瞬态/扫描案例、最小 Streamlit 工作区与 AppTest。详见 `docs/export_and_ui.md`。
- [x] 任务 5（W5）：完整验证脚本、Phase 1 图表/表格/`validation_summary.json`、有限域登记、Phase 1 闸门评审与文档收口。结果见 `results/phase1_report.md` 与 `docs/validation.md`。

**G1 状态**：在合成/解析基准范围内通过（`scripts/run_validation.py` 9/9、pytest、AppTest、无头健康检查、CI）。开放项：真实许可 Ar 数据核对、真实装置定量验证。

### Phase 2 任务清单（已完成，合成基准范围）

- [x] 任务 1：合成金属速率数据集 `ar_metal_synthetic_rate_benchmark_v0.1`（Al/Cu 电离，LF sha256）与合成靶闭合参数 `ar_metal_synthetic_targets_v0.1.json`；加载器与测试。
- [x] 任务 2：Ar–金属五态 0D 全局模型（`global_ar_metal.py`）：双离子准中性、Bohm 壁面损失、靶离子通量/溅射源、金属电离能量损失/损失闭合、逐点守恒诊断、FD Jacobian。
- [x] 任务 3：模式 B DC 映射（`dcms_electrical_operating_point`）、稳态/瞬态求解器（`metal_solver.py`）、电压扫描、累计闭合诊断；`PlasmaState` 金属导出与 CLI `metal-steady/transient/scan`。
- [x] 任务 4：推理/UQ（`inference/least_squares.py`、`uq.py`、`electrical_identifiability.py`）：有界 NLS、秩/条件数/相关、轮廓似然、局部弹性/UQ、电学单源不可辨识反例。
- [x] 任务 5：`scripts/run_phase2_validation.py`、`results/phase2_report.md`、`phase2_validation_summary.json`、4 图/表/3 导出状态、6 域 + 7 排除有限域登记、`docs/metal_model.md`、`docs/inference_uq.md`、`docs/validation_phase2.md`、ADR-0004、CI 与治理测试。

**G2 状态**：`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`（8/8 脚本检查；合成基准范围）。开放项：真实 Al/Cu 数据、真实装置定量验证、金属 CR/光谱（另立任务）。

### Phase 3 任务清单（已完成，合成基准范围）

- [x] 任务 1：`discharge/irm.py`：周期 `HipimsWaveform` 与梯形脉冲构造；`IrmParameters`；10 态双区 IRM（每区 `Ar/Ar+/M/M+/e` 五态）；局域准中性；体积加权守恒输运/能量交换；靶/壁损失；金属电离；显式 SEE 鞘层加热拆分；稀薄化与自溅射有效闭合；速率缓存表与冷极限；诊断/闭合。
- [x] 任务 2：`discharge/irm_solver.py`：逐周期 BDF 对数状态 + 7 累计诊断态；收敛判据与周期摘要；更紧 `rtol` 的 201 点解析周期；独立稠密网格能量汇总。
- [x] 任务 3：`export.py::hipims_periodic_to_plasma_state`（IR/bulk 双区、201 时刻、`eedf=None`、两区吸收功率和=`P_abs`、provenance/applicability）；CLI `hipims-periodic`。
- [x] 任务 4：`scripts/run_phase3_validation.py`、`results/phase3_report.md`、`phase3_validation_summary.json`、3 图、表、时间分辨状态、6 域 + 8 排除有限域表；低/基准/高功率趋势与宽泛文献量级/趋势核对（合成模型，非真实装置验证；余辉低 Te 外推显式标注）。
- [x] 任务 5：`docs/irm_model.md`、`docs/validation_phase3.md`、ADR-0005、治理/架构/契约/导出/来源/验证/README/路线图更新、CI 与仓库治理测试扩展。

**G3 状态**：`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`（8/8 脚本检查；合成基准范围）。开放项：真实 HiPIMS 波形/材料数据、真实装置验证、有效闭合标定、余辉低 Te 合成外推、逐时间/逐区 EEDF（需升 schema + ADR/迁移）。

### Phase 4 任务清单（已完成，合成基准范围）

- [x] 任务 1：`surface/parameters.py`、`berg.py`、`protocols.py`、`solver.py`：legacy Berg 三态 ODE/解析 Jacobian/派生通量/6 态守恒预算/模式分类；稳态分支/折叠/根/解析稳定性；动态协议、双向扫描/跃迁、稳态一致性；N₂/AlN 默认合成案例与 legacy O₂ 回归案例。
- [x] 任务 2：`surface/inference.py`：合成观测、有界 NLS 反演（复用 `inference` 层）、轮廓似然、留出验证、OES-only 基准；legacy 金标准 `results/phase4/tables/legacy_regression_reference.json` 回归（不 import legacy）。
- [x] 任务 3：`surface/coupling.py`：PlasmaState 边界提取（离子通量/能量/IR-bulk 稀薄化，通量加权有效聚合、显式覆盖、失败报错）；表面反馈描述符；Phase 2 放电↔Berg 稳态双向耦合迭代、守恒与 provenance；Phase 3 状态表面响应。
- [x] 任务 4：CLI `berg-branch`/`berg-coupled`；`scripts/run_phase4_validation.py`、`results/phase4_report.md`、`phase4_validation_summary.json`、3 图、表、耦合状态、6 域+8 排除有限域登记。
- [x] 任务 5：`docs/berg_surface.md`、`docs/validation_phase4.md`、ADR-0006、README/路线图/架构/契约/来源/验证文档、CI 与仓库治理测试。

**G4 状态**：`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`（8/8 脚本检查；合成基准范围）。开放项：真实 Al–N₂/AlN 表面参数与真实装置验证、详细 N/N₂ 化学与 CR/光谱、空间/亚表面表面动力学、脉冲分辨表面耦合、`PlasmaState` 无 N/N₂ 字段（schema 不变，ADR-0006）。

### Phase 5 任务清单（已完成，合成基准范围）

- [x] 任务 1：`inference/assimilation.py`：合成模式 C 观测模型（电学电流 + Ar OES 代理 + 金属吸收密度）、独立重复训练/留出 DC 工况数据、渐进融合可辨识性、物理基线 NLS、代理辅助物理精修、物理协方差、轮廓似然（电学单源平坦 vs 全融合有界）、MC/线性 UQ 检验、留出验证、Mode C 导出。
- [x] 任务 2：`inference/surrogate.py`：受限参数盒张量 Chebyshev 响应面（log 输出、域外抛错/回退）、独立测试点误差统计、前向/拟合加速基准；明确非端到端黑箱、最终物理精修。
- [x] 任务 3：`inference/process_optimization.py`：仿真层 N₂/AlN 工艺窗口扫描与约束优化（稳定态、θ_t≤0.5、最大化化合物沉积通量），无真实设备/闭环。
- [x] 任务 4：`export.py` 扩展 `EXPORT_MODES=("A","B","C")` 与 Mode C 功率来源标签；`export_mode_c_state` 传播 ne/Te/Al/Al+ 不确定度与完整 provenance；`PlasmaState v0.1` schema 不变（ADR-0007）。
- [x] 任务 5：`scripts/run_phase5_validation.py`（9/9 PASS，约 30 s）、`results/phase5_report.md`、`phase5_validation_summary.json`、3 图、表、Mode C 状态、6 域+8 排除有限域登记；`docs/data_assimilation.md`、`docs/validation_phase5.md`、ADR-0007、治理/CI/测试更新。

**Phase 5 状态**：`PASS_FOR_SYNTHETIC_BENCHMARK_SCOPE`（9/9 脚本检查；合成基准范围）。开放项：真实 OES 标定/实验数据/装置验证/闭环、脉冲/反应溅射模式 C 同化、更广域/多保真代理、多目标/鲁棒优化、`PlasmaState` 新字段（需升版 + ADR）、金属 CR/光谱与 ArSpecTwin 协作。**当前主线任务清单已收口；无下一阶段自动启动。**

任务划分时保持接口先定：合成/占位数据仅用于数值与流程验证，**不得把占位/合成结果标为真实物理或实验验证**；新阶段启动需用户明确确认。

### Phase 6 任务清单（已完成，数值/软件范围；物理验证 BLOCKED）

- [x] **W6.1 数据资产与来源管理**：`data/credibility.py` 六类 source_class + 保守混合可信度；`data/requirements.py` + 27 项 `data_requirement_registry_v0.1.json`；`RateDataset`/`MetalTarget` 来源字段与 `load_target_manifest`（外部/受限本地闸门）；`ingest.py`/manifest `source_class`；`export.py`/`surface/coupling.py` 传播可信度、便携 manifest 引用与目标/表面组件；`tests/data/test_credibility.py`。
- [x] **W6.2 物理模型闭合审查**：`capabilities.py` + `model_capabilities_v0.1.json`；`discharge/consistency.py`（Mode B 电流/通量/SEE/功率、IRM 功率分区/周期闭合/外推标志、符号约定、Bohm 诊断比说明）；`docs/phase6_audit.md`；`tests/data/test_requirements_capabilities.py`。
- [x] **W6.3 工况输入与独立验证**：`workflows.py`（`DeviceConfig`/`ConditionConfig` v0.1.0、`run_condition_config`、run record 哈希）；`discharge/waveform_io.py`（CSV 单位/极性/周期/端点/异常值/重采样/元数据）；`examples/configs/`、`examples/waveforms/`；`data/benchmarks.py` + `literature_benchmark_registry_v0.1.json`（物理验证阻塞登记、拒绝合成替代）；`docs/data_requirements.md`、`tests/discharge/test_waveform_io.py`、`tests/test_workflows.py`。
- [x] **W6.4 统一科研工作台**：`app/unified_workbench.py` + `app/streamlit_app.py` 路由（保留 Phase 1 兼容页面）；纯 Ar/DCMS/HiPIMS/Berg/演化/反演 UQ/数据适用域/导出验证；`analysis.py`；`docs/workbench.md`；`tests/test_app.py`（保持通过）与 `tests/test_app_phase6.py`。
- [x] **W6.5 ArSpecTwin 联通准备**：`interop.py`（`arspec_cr_request v0.1.0` 文件适配器，Ar/Ar+/总 Ar 映射、Ar* 非光谱能级、时间/分区逐记录、EEDF/单位/不确定度、`spectral_forward.included=false`）；`docs/interop/arspec_cr_request_v0.1.md` + 样例 JSON；`tests/test_interop.py`；无运行期依赖。
- [x] **W6.6 工程收口**：软件版本 0.2.0；README/AGENTS/roadmap/architecture/data_provenance/validation/contract/export_ui 同步；CI Python 3.11–3.13 矩阵、ruff、compileall、wheel build、Phase 6 CLI smoke；ADR-0008；`docs/license_review.md`（仅建议，不添加 LICENSE）；`scripts/run_phase6_validation.py`、`results/phase6_report.md`、`phase6_validation_summary.json`、`results/phase6/`。

**Phase 6 状态**：`PASS_FOR_NUMERICAL_AND_SOFTWARE_SCOPE_PHYSICAL_VALIDATION_BLOCKED`（9/9 脚本检查；数值/软件范围通过；物理验证 BLOCKED）。开放项/阻塞：独立许可文献/装置基准、真实 Ar/Al/Cu/N₂ 数据与诊断、PIC-MCC/详细化学、光谱正演与许可证决定。

### Phase 7 任务清单（已完成，模块级真实数据与独立基准；器件级验证 BLOCKED）

- [x] **Task 0 Phase 6 收口**：`validate_origin_source_class` 强制 origin/source_class 一致；`assemble_model_credibility` 将波形与 effective_closures 纳入并由 export/workflows/UI 共用；非零 Vp/±V 与极性测试；CLI/config/UI/导出来源一致。
- [x] **Task 1 真实物理数据**：`data/external.py`（LXCat TXT/IEEJ/ALADDIN 解析、集总激发、manifest 构建）；`scripts/ingest_local_physical_data.py`；5 个本地受限真实数据集；公开 CC BY 4.0 `ar_al_cu_literature_targets_v0.1`；27 项需求 `phase7_status` 更新（acquired=9/source_found=2/theory=6/missing=10）。
- [x] **Task 2 独立基准**：独立解析 EEDF 速率积分、数据集对比（含本地 ArSpecTwin 软件交叉参考）、独立纯 Ar 直接求解器、Ar–Al/Cu DCMS 真实数据 vs 合成、文献靶拟合公式核验、独立 Berg Radau 求解器。
- [x] **Task 3 HiPIMS 可信度**：真实数据 Te 有效域 [0.03,5] eV 使有效域占比 1.000（合成 0.195）；多功率/气压/脉宽扫描、±15% 闭合参数敏感性、初始态/周期残差；IRM 诊断靶 Bohm 电流/比值与 6 DCMS + 7 IRM 工况分布。
- [x] **Task 4 ArSpec 闭环**：真实纯 Ar/Ar–Al DCMS/Ar–Al HiPIMS `arspec_cr_request v0.1` 样例与语义核对；不修改 ArSpecTwin、无运行期依赖。
- [x] **验证/工程**：`scripts/run_phase7_validation.py` 11/11 PASS（约 90 s，本地数据）；CI 接口模式与全量回归；`results/phase7_report.md`、`phase7_validation_summary.json`、`results/phase7/`；`docs/phase7_data_and_benchmarks.md`、`docs/validation_phase7.md`、ADR-0009。

**Phase 7 状态**：`PASS_FOR_NUMERICAL_AND_INDEPENDENT_MODULE_BENCHMARK_SCOPE_DEVICE_VALIDATION_BLOCKED`（本地数据模式）；器件级验证 BLOCKED；raw 受限数据未入库。
