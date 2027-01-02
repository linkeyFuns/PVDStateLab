# ADR-0019: Phase 16C 科学计算内核收口、严格最终分辨周期门禁、气体固定点加速与统一 PlasmaState v0.2 真实状态

日期：2027-01-02。状态：已采纳。

## 背景

Phase 16A 交付了完整周期扩展耦合与 B 线只读交接，但审查发现最终密集分辨周期状态变化（`final_resolved_max_log_state_change`）仅作为一致性检查，部分六配置结果在最终分辨周期变化超过周期容差 `1e-4` 时仍被标记为已收敛；Cu Case I 逐项/联合扩展耦合尚未完整执行；双群反应速率、能量交换边界与速率有效域缺少系统审计和数值敏感性证据；PlasmaState 仍为 v0.1，无法直接承载动态气体、电子群、能级与统一可信度字段；慢中性气体固定点收敛代价高；五类基准算例与缺失 evaluated 数据的阻塞状态需要分层收口。

## 决策

1. **严格最终分辨周期门禁（WP1）**
   - 周期求解收敛必须同时满足：`final_resolved_max_log_state_change <= periodic_tolerance`、`last_iteration_max_log_state_change <= periodic_tolerance`、`max_closure_relative <= closure_tolerance`、`pulse_energy_imbalance_relative <= closure_tolerance` 及粒子/能量闭合检查。
   - 若最终密集分辨周期变化超出容差，求解器执行显式 retry；预算耗尽时抛出 `HipimsPeriodicSolveError(event="final_resolved_state_change_exceeds_tolerance")`，不返回伪收敛结果。
   - 检查点复用同样按 `final_resolved <= periodic_tolerance` 校验，旧版宽松阈值不再接受。
   - Phase 16C 在 Al 锚点上严格重算六种配置（`base`/`gas`/`ar_star`/`two_group`/`gas_ar_star`/`all`），并加入负向控制验证超容差指标必被拒绝。

2. **真实 Cu Case I 扩展耦合消融（WP2）**
   - 在本地受限 digitized Gudmundsson 2022 Case I 波形与 resolved-Cu 低 Te 截面扩展模型范围内，逐项与联合开启动态中性气体、有效 Ar* 池、在线 Penning 与冷热双群电子；保留 `published_fit_scope_claimed=false` 与 `device_validation_eligible=false`。
   - 输出每组配置的严格收敛指标、守恒审计、气体能量账本、失败诊断与相对 `base` 的消融量；未收敛配置保留失败状态与错误类型，不隐藏、不调参掩盖。
   - 实测：`base`/`gas`/`ar_star_pool`/`ar_star_penning`/`all` 严格收敛（1/48/14/20/38 周期；`all` 最终分辨 log 变化 8.061e-5、闭合 1.185e-7）；`two_group` 在 40/80 周期预算后以 `final_resolved_state_change_exceeds_tolerance` 失败（第 80 周期最终分辨变化 6.500e-4 >1e-4，末周期最大闭合 5.282e-7、脉冲能量不平衡 2.433e-7），失败诊断与末状态保留并写入指纹校验的失败缓存。相对 `base`，`all` peak Te_ir −17.72%、peak ne_ir +73.81%、peak Bohm +71.24%，吸收加热能不变。

3. **冷热电子速率、守恒、有效域与数值敏感性（WP3）**
   - 在保存的周期时间网格上独立重算双群密度加权速率并与模型主网络速率比较，要求相对误差 `<=1e-10`；审计冷/热温度范围与速率有效域标签。
   - 对 Al/Cu 完整耦合周期解做密集粒子/能量守恒和气体能量账本审计（Cu `two_group` 因严格未收敛无严格周期产物，显式跳过并保留 WP2 失败诊断）；对时间步长/容差/方法做单周期探索性敏感性对照（仅用于探索，不改变生产门禁），并对输出网格 `31` 与 `61` 点做周期求解敏感性对照。
   - 实测：独立重算密度加权群速率最大相对误差 Al all IR `1.71e-14`/bulk `1.52e-13`、Cu all/gas/base `≤1e-13`；Al all 与 Cu all/gas/base 密集守恒全部通过；探索性敏感性 BDF `1e-4..1e-7` 与 Radau `1e-5/1e-6` 全部完成且有限，相对参考端态最大 log 差 `3.407e-3`/`2.806e-4`/`8.707e-5`/`4.249e-6`/`9.480e-6`/`1.460e-5`，输出网格 31 vs 61 差 `0.0`。敏感性审计按设置透明捕获运行时警告：参考解 1 条、BDF `1e-4..1e-7` 16/5/2/2 条、Radau `1e-5/1e-6` 42/39 条（`invalid value encountered in scalar subtract` 于气体能量账本试探残差，部分设置另含 `overflow encountered in dot`），所有完成行端态有限，生产严格解与密集审计不含 NaN/Inf，未隐藏警告或放宽门禁。
   - 显式记录能量/粒子闭合限制：Ar* 猝灭/壁损失/Penning 移除 Ar* 但不把激发能返还电子；Penning 电离不注入电子动能；逐级电离额外能损默认 0 eV；resolved Cu 2P 为积分状态之外的 QSS。

4. **PlasmaState v0.2 语义统一与真实周期状态交付（WP4）**
   - 与 Phase 16B 统一 `PlasmaState v0.2`（`SCHEMA_VERSION="0.2.0"`）加法字段语义：`gas_density_m3`、`gas_internal_energy_density_J_m3`、`electron_groups`、`species_totals_m3`、`level_populations_m3`；加载兼容 `0.1.0`/`0.2.0` 并记录迁移 provenance；JSON 严格拒绝 NaN/Infinity。
   - 真实 Cu Case I 完整耦合周期解导出规范化物种（`Cu` 仅基态 2S1/2，`Cu+`；`Ar*` 仅有效池且禁止进入能级表）、4 个 resolved Cu 能级、双群闭合（冷热密度之和等于总电子密度，不重复计数）、动态气体闭合与可信度标记；交付标准化状态 manifest + NPZ 到 `results/phase16c/states/`，并在报告中给出校验与哈希。

5. **慢气体固定点加速与严格对照（WP5）**
   - 保留默认求解器 `acceleration="none"` 的既有行为；新增 Anderson type-II 气体子空间候选加速（对数坐标、步长裁剪与安全回退），仅作用于动态中性气体慢变量，所有扩展耦合指标与严格门禁保持不变。
   - 发现：对动态中性气体，单周期严格残差 `<=1e-4` 并不唯一钉住慢体气体固定点——WP1 未加速序列尾部慢模态收缩比约 `0.995`（`rho≈0.9948`），使固定点偏移上界约 `residual/(1-rho)≈0.019`；原 WP1 严格解与 Anderson 严格解最终状态相差约 `1.9%`，而快状态差异仅 `~1e-5`。
   - 因此严格对照的未加速基线不是仅停在 WP1 产物，而是从 WP1 终态以未加速生产映射继续 900 周期（每 100 周期 checkpoint，迭代容差 `1e-12`）以钉住慢气体模态，再以生产门禁 `periodic_tolerance=1e-4` 严格复验；同时保留原 WP1 严格解相对 Anderson 的偏移作为慢模态诊断。快状态积分抖动约 `1e-5`，因此不能用常规停止在 `1e-6` 单周期容差下直接收敛，必须显式续算。
   - 在 Al gas 配置上要求钉住固定点的未加速解与 Anderson 严格解最终状态对数变化 `<=1e-3`、观测量相对差 `<=1e-2`，并记录相对完整未加速续算的周期/时间减少。对 Cu gas 报告 Anderson 严格算例与有限预算未加速诊断，不将诊断冒充固定点一致结论。
   - 实测（Al gas）：未加速钉住解 1128 周期（WP1 227 + 续算 900 + 严格复验 1）、637.66 s，最终状态最大 log 变化 1.906e-4 ≤1e-3，观测量最大相对差 1.907e-4 ≤1e-2；Anderson 严格解 14 周期、5.05 s（施加 12 周期、0 回退），周期/时间减少 80.57×/126.30×。原 WP1 严格产物相对 Anderson 最终状态差 1.946e-2、观测量最大差 1.965e-2（仅作慢模态诊断，不用于对照判定）。Cu gas Anderson 48 周期严格收敛（施加 34、0 回退）；未加速 8 周期预算诊断失败（末周期 log 变化 8.582e-2），不作为固定点一致基线。

6. **五类基准算例与数据分层（WP6）**
   - 覆盖纯 Ar 稳态、Ar–Al DCMS、Ar–Cu DCMS、Ar–Al HiPIMS 与 Ar–Cu HiPIMS；保持 `evaluated` / `literature` / `theoretical` / `synthetic` 分层，分开报告数值收敛、速率有效域与物理维持。
   - 缺失的可获取数据优先检索摄取；确实缺乏可获取的 verified evaluated Ar* 猝灭/Penning、Cu 高能级跃迁速率与完整 Al 分辨网络继续显式 BLOCKED，不伪造、不将理论 BEB 层冒充 evaluated，不降低门禁或阈值。

## 后果

- 正向：任何最终分辨周期变化超过容差的解都不再被标记为收敛；六配置严格复验与 Cu Case I 消融/守恒/失败诊断可复跑；双群速率守恒与敏感性证据齐备；B 线与计算内核共享同一 v0.2 状态语义并拿到真实周期状态；慢气体求解在严格门禁下显著减少周期数与时间；五类基准与数据阻塞一目了然。
- 负向/未闭合：动态气体、Ar* 与双群参数仍为显式未标定有效假设；严格 published-fit 全周期可信仍未建立；evaluated Ar* 猝灭/Penning、Cu 高能级跃迁速率与完整 Al 分辨网络仍 BLOCKED；Ar* 能量回流与 Penning 电子能量注入限制显式保留；单周期严格容差对慢中性气体固定点不充分，需要续算或加速并以固定点容差对照，快状态数值抖动下限约 `1e-5`；器件级验证保持 BLOCKED；不修改 B 线 UI 或 ArSpecTwin 仓库，不合并 PR。
