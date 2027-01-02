# Phase 16C 验证与验收（科学计算内核收口与集成里程碑）

更新：2027-01-02。分支 `feat/phase16c-physics`（基线 Phase 16A PR #12 最新提交 `174eca4`）。Gate：`PARTIAL_PASS_SCIENTIFIC_KERNEL_WITH_EXPLICIT_BLOCKED_DATA_AND_DEVICE_GAPS`。官方证据：[results/phase16c/phase16c_report.md](../results/phase16c/phase16c_report.md)、[results/phase16c/phase16c_validation_summary.json](../results/phase16c/phase16c_validation_summary.json)、[results/phase16c/tables/evidence_hashes.csv](../results/phase16c/tables/evidence_hashes.csv)。

复现：
```bash
PYTHONPATH=src .venv/Scripts/python.exe scripts/run_phase16c_validation.py --require-local-data
PYTHONPATH=src .venv/Scripts/python.exe -m pytest -o addopts="" -q
```

## 1. 检查结果

`PARTIAL_PASS_SCIENTIFIC_KERNEL_WITH_EXPLICIT_BLOCKED_DATA_AND_DEVICE_GAPS`：core checks passed=`true`，**12 PASS / 0 FAIL / 1 BLOCKED**（13 项检查；BLOCKED 为 evaluated 数据缺口）。证据检查路径无本机绝对路径；`device_validation_eligible=false`、`published_fit_scope_claimed=false`。本地受限数据仅从 gitignored `data_local/` 读取，未进入公开证据。

| 检查 ID | 状态 | 说明 |
|---|---|---|
| `P16C-WP1-STRICT-FINAL-RESOLVED-GATE-01` | PASS | 最终分辨周期状态变化严格门禁、负向控制与 Al 六配置严格复验 |
| `P16C-WP1-CONSERVATION-EXTENSIONS-01` | PASS | 六配置密集守恒、气体账本、速率有效域与扩展活动检查 |
| `P16C-WP2-CU-ABLATION-DIAGNOSTICS-01` | PASS | 真实 Cu Case I 六配置消融执行与失败诊断完整性 |
| `P16C-WP2-CU-FULL-COUPLED-CONVERGED-01` | PASS | Cu Case I 动态气体+Ar*+Penning+双群全耦合严格收敛 |
| `P16C-WP2-CU-CONSERVATION-01` | PASS | 已收敛 Cu 配置守恒审计与气体能量账本 |
| `P16C-WP3-TWO-GROUP-RATES-CONSERVATION-01` | PASS | 双群边界/速率恒等式、严格解密集守恒与速率有效域审计 |
| `P16C-WP3-NUMERICAL-SENSITIVITY-01` | PASS | 时间步长/容差/方法/输出网格探索性敏感性已完成 |
| `P16C-WP4-PLASMASTATE-V02-STATE-01` | PASS | PlasmaState v0.2 真实周期状态交付与闭合/可信度校验 |
| `P16C-WP5-ANDERSON-GAS-STRICT-COMPARISON-01` | PASS | Anderson 气体加速与钉住慢模态的未加速 Al gas 解严格一致 |
| `P16C-WP5-CU-GAS-ACCELERATION-01` | PASS | Cu gas Anderson 严格收敛；有限预算未加速失败诊断显式保留 |
| `P16C-WP6-FIVE-BENCHMARKS-01` | PASS | 纯 Ar / Ar–Al DCMS / Ar–Cu DCMS / Ar–Al HiPIMS / Ar–Cu HiPIMS 五类基准与分层 |
| `P16C-WP6-EVALUATED-DATA-GAPS-01` | BLOCKED | evaluated Ar* 猝灭/Penning、Cu 高能级跃迁速率、完整 Al 分辨网络缺口 |
| `P16C-EVIDENCE-PATHS-01` | PASS | 公开证据无本机绝对路径 |

## 2. WP1 严格最终分辨周期门禁与 Al 六配置复验

修复内容：`solve_periodic_hipims` 的收敛判定与检查点复用均要求 `final_resolved_max_log_state_change <= periodic_tolerance`；若最终密集分辨周期状态变化超出容差，求解器执行显式 retry；预算耗尽时抛出 `HipimsPeriodicSolveError(event="final_resolved_state_change_exceeds_tolerance")`，不再把超容差周期解标记为收敛。生产门禁保持 `periodic_tolerance=1e-4`、`closure_tolerance=1e-5`；Al 求解器容差 `(rtol, final_rtol)` 为 `base/gas/two_group/gas_ar_star=(1e-5,1e-5)`、`ar_star/all=(1e-6,1e-6)`，输出每周期 31 点。

负向控制：`good_metrics_accepted=true`、`final_resolved_above_tolerance_rejected=true`（构造 `final_resolved > periodic_tolerance` 时 `final_resolved_within_tolerance=false`，整解拒绝）。

本地真实数据 Al 锚点（Raadu 2011 参考几何/波形，本地 Ar/Al 真实数据；气体/Ar*/双群参数为显式未标定有效假设）六配置严格复验：

| 配置 | state_size | n_periods | 最终分辨 log 变化 | 迭代末 log 变化 | 最大闭合 | 脉冲能量不平衡 | 全周期/主相位速率有效分数 | Ar 耗尽 |
|---|---|---|---|---|---|---|---|---|
| base | 10 | 19 | 6.0087e-5 | 8.8607e-5 | 3.3668e-6 | 3.3137e-6 | 1.0 / 1.0 | 0.19020 |
| gas | 12 | 227 | 9.9427e-5 | 9.9896e-5 | 4.2781e-6 | 4.3741e-6 | 1.0 / 1.0 | 0.18983 |
| ar_star | 12 | 20 | 7.2241e-5 | 1.6275e-5 | 6.7660e-7 | 5.4205e-7 | 1.0 / 1.0 | 0.19205 |
| two_group | 12 | 22 | 6.1711e-5 | 8.4185e-5 | 8.2477e-6 | 8.2458e-6 | 0.92954 / 0.066225 | 0.19106 |
| gas_ar_star | 14 | 131 | 5.0615e-5 | 5.0890e-5 | 4.1481e-6 | 4.0101e-6 | 1.0 / 1.0 | 0.19166 |
| all | 16 | 6 | 9.9324e-5 | 9.9807e-5 | 5.3163e-7 | 4.1963e-7 | 0.92954 / 0.066225 | 0.19217 |

- 六配置全部 `strict_ok=true`、`closure_ok=true`、`conservation_audit_ok=true`、`gas_ledger_ok=true`；扩展活动检查 `gas_temperature_non_isothermal=true`、`ar_star_present=true`、`penning_active=true`、`two_group_hot_gt_cold=true`。
- `two_group` 与 `all` 因密集周期热群 IR 峰值温度约 6.76/6.66 eV（保存的 31 点网格热群 IR 峰值 5.80/5.75 eV，模型窗口内时间比例 0.9355）超过发布速率上界 5 eV，全周期速率有效分数降至 0.9295、主相位降至 0.0662，`published_fit_scope_claimed=false`（未外推合规声明）。
- 相对 `base`，`all` peak Te_ir −23.38%、peak ne_ir +31.28%、peak Bohm +7.52%、金属离子份额 −25.08%、自溅射份额 −21.31%；吸收加热能/脉冲保持 0.0125479613 J 不变。

## 3. WP2 真实 Cu Case I 扩展耦合消融与失败诊断

本地受限 Gudmundsson 2022 Case I 数字化波形与 resolved-Cu 低 Te 截面扩展模型范围，Cu 求解器容差 `rtol=1e-6`、`final_rtol=1e-7`、`periodic_tolerance=1e-4`、`closure_tolerance=1e-5`、31 输出点：

| 配置 | n_periods | 最终分辨 log 变化 | 最大闭合 | 脉冲能量不平衡 | 严格/审计 | 加速 | 说明 |
|---|---|---|---|---|---|---|---|
| base | 1 | 2.1244e-5 | 8.8739e-7 | 1.2097e-7 | true / true | none | 基线 |
| gas | 48 | 5.0688e-5 | 5.8055e-7 | 1.8823e-7 | true / true | anderson_gas（施加 34） | 动态中性气体 |
| ar_star_pool | 14 | 6.7077e-5 | 1.2029e-6 | 1.2813e-7 | true / true | none | Ar* 动态池 |
| ar_star_penning | 20 | 5.5919e-5 | 4.6741e-7 | 3.8378e-8 | true / true | none | Ar* 池+在线 Penning |
| two_group | — | — | — | — | false / — | none | 失败：40/80 周期预算耗尽 |
| all | 38 | 8.0612e-5 | 1.1851e-7 | 3.9554e-8 | true / true | anderson_gas（施加 17） | 全耦合严格收敛 |

- `two_group` 失败诊断完整保留：`event="final_resolved_state_change_exceeds_tolerance"`、第 80 周期最终分辨 log 变化 `6.500e-4 > 1e-4`；末周期最大闭合 `5.2818e-7`、脉冲能量不平衡 `2.4327e-7`（表明失败来自严格最终分辨状态变化，不是闭合失败）；失败前状态与指纹校验的失败诊断缓存保留（`data_local/phase16c/wp2_states/`），不伪造收敛。
- 已收敛配置守恒审计与气体能量账本全部通过；`all` 相对 `base`：peak Te_ir 2.1209 vs 2.5776 eV（−17.72%）、peak ne_ir 1.3575e20 vs 7.8102e19 m⁻³（+73.81%）、peak Bohm 67.036 vs 39.147 A（+71.24%）、peak Te_bulk −12.92%、Ar 耗尽 −0.137%，吸收加热能/脉冲保持 0.02490215 J 不变；`gas`/`ar_star_pool`/`ar_star_penning` 单独相对 `base` 的最大相对差分别约 0.26%/0.10%/0.33%（均见 summary 的 `comparisons_vs_base`），说明 Cu Case I 消融中双群电子是主要耦合效应。
- 模型范围说明：低 Te 截面扩展模型、有效气体/Ar*/双群参数未标定；`published_fit_scope_claimed=false`、`device_validation_eligible=false`。

## 4. WP3 冷热电子速率、守恒、有效域与数值敏感性

- 双群边界/解析导数/非法域拒绝通过（`roundtrip_boundary_ok=true`、`analytic_derivative_ok=true`、`hot_zero/hot_equal_total_ir/hot_equal_total_bulk/negative_ar_star` 均显式报错）；群速率公式 `k_group=(n_cold*k(Te_cold)+n_hot*k(Te_hot))/n_e` 回写主网络与能量损失，无重复计数。
- 在保存的周期时间网格上独立重算 Al/Cu 严格周期解的双群速率：`al_wp1_all` IR/bulk 最大相对误差 1.7056e-14 / 1.5243e-13；`cu_wp2_all`、`cu_wp2_gas`、`cu_wp2_base` 的 `two_group_active` 配置与 `all` 均通过（最大相对误差 ≤1e-13），`group_rate_identity_ok=true`。
- 密集粒子/能量守恒与气体账本审计（Gauss-Legendre 自适应密集区间）：`al_wp1_all`、`cu_wp2_all`、`cu_wp2_gas`、`cu_wp2_base` 全部 `conservation_audit_ok=true`；Cu `two_group` 因 WP2 严格未收敛、无严格周期产物，显式记录 `skipped_dense_audit_cases`（原因保留在 WP2 失败诊断），未用非严格状态替代审计。
- 速率有效域标签完整保留；热群峰值超 5 eV 的配置 `within_rates_validity=false` 与 `published_fit_scope_claimed=false` 如实记录。
- 显式能量/粒子限制：Ar* 猝灭/壁损失/Penning 移除 Ar* 但不把储存激发能返还电子；Penning 电离不注入电子动能；逐级电离额外能损默认 0 eV；resolved Cu 2P 为积分状态外的代数 QSS。
- 探索性敏感性（仅探索，不改变生产门禁；参考解 BDF `rtol=1e-8`）：BDF `1e-4/1e-5/1e-6/1e-7` 与 Radau `1e-5/1e-6` 全部完成且有限；相对参考端态最大 log 差分别为 3.407e-3、2.806e-4、8.707e-5、4.249e-6、9.480e-6、1.460e-5；输出网格 31 vs 61 均 1 周期收敛且 `final_state_max_log_change_31_vs_61=0.0`。
- 运行时警告透明记录（WP3 敏感性审计捕获，未隐藏、未用于放宽门禁或掩盖失败）：参考解 BDF `rtol=1e-8` 捕获 1 条 `invalid value encountered in scalar subtract`（`irm.py:2526` 气体能量账本残差在求解器试探评估阶段出现）；各设置总警告数 BDF `1e-4/1e-5/1e-6/1e-7` = 16/5/2/2，Radau `1e-5/1e-6` = 42/39，消息均为 `invalid value encountered in scalar subtract`，其中 BDF `1e-4` 与 Radau `1e-6` 另包含 `overflow encountered in dot`（numpy 线性代数试探阶段）。所有探索性设置 `status=completed`、端态与相对参考差有限；生产严格解、密集守恒审计与验收状态不含 NaN/Inf 且严格门禁通过；逐设置计数与消息见 `results/phase16c/tables/wp3_sensitivity_summary.json`/`wp3_sensitivity.csv`。

## 5. WP4 PlasmaState v0.2 语义统一与真实周期状态交付

- 契约：`SCHEMA_VERSION="0.2.0"`；新增可选字段 `gas_density_m3`、`gas_internal_energy_density_J_m3`、`electron_groups`、`species_totals_m3`、`level_populations_m3`；严格 JSON 拒绝 `NaN`/`Infinity`；加载兼容 `0.1.0`（加法可选扩展迁移并记录 `provenance.schema_migrations`）与 `0.2.0`。
- 交付状态（`results/phase16c/states/`）：
  - `cu_case1_periodic_all`：manifest `plasma_state.json`（115262 bytes，SHA-256 `b236b2b21637286a84ff3f43fcae247382a7c9611412d558ceff4c34973c031b`）+ `plasma_state.npz`（SHA-256 `d2c79253034916a3f1eb1a155dec7ba54dcb10c10ffc80dd12ccf19ba04706ff`）；`schema_version=0.2.0`、`mode=B`、31 时间点、IR/bulk 两区。
  - `al_anchor_periodic_all`：manifest `plasma_state.json`（94632 bytes，SHA-256 `fb6358a43408f9ecf4dafe429e04a6717e7faf524d2948ace2a705de5262bc67`）+ `plasma_state.npz`（SHA-256 `be96a4bcc45822b29800f81efec31f28e97dcb0576d3b741bf7d8b6a1eb35080`）。
- 校验全部通过：规范物种统一、动态气体压力闭合 `P=n_g k_B T`、气体热内能闭合 `u=1.5 n_g k_B T`、双群密度/能量闭合（冷热群之和闭合到总电子密度与总电子热能，无重复计数）、`species_totals_m3` 闭合、Cu 4 能级 `2S1_2_ground/2D5_2/2D3_2/2P` 且 `species_densities_m3["Cu"]` 仅基态、`Ar*` 仅有效池且绝不进入 `level_populations_m3`、`credibility_device_validation_false=true`、`credibility_published_fit_claim_false=true`、`physical_validation_not_claimed=true`、严格 JSON 与往返加载 `roundtrip_ok=true`。
- 未修改 B 线 UI `src/pvdplasmatwin/app/unified_workbench.py` 与 B 线 worktree；仅共享 v0.2 契约语义。

## 6. WP5 慢中性气体固定点加速与严格对照

- 默认求解器 `acceleration="none"` 保持既有行为；新增 Anderson type-II 气体子空间候选加速，仅作用于动态中性气体能量对数坐标（历史深度 4、阻尼 1.0、起始周期 2、最大 log 步 0.5、步长裁剪与安全回退），所有扩展耦合与严格门禁不变。
- 慢模态发现：Al gas 的 WP1 严格产物虽满足单周期 `periodic_tolerance=1e-4`，但尾部慢模态收缩比 `rho≈0.994831`（每周期尾部 log 斜率 −0.005182），固定点偏移上界 `residual/(1-rho)≈0.019235`；因此严格对照的未加速基线不能只停在 227 周期的 WP1 产物，而是以其终态为初值，用未加速生产映射续算 900 周期（每 100 周期 checkpoint、迭代容差 `1e-12`）钉住慢气体模态，再以标准 `periodic_tolerance=1e-4` 严格复验 1 周期。
- Al gas 严格对照：未加速钉住解 1128 周期（WP1 227 + 续算 900 + 严格复验 1）、637.66 s，最终分辨 log 变化 6.859e-5、最大闭合 1.718e-6；Anderson 严格解 14 周期、5.05 s（施加 12 周期、0 回退），最终分辨 log 变化 4.497e-5、最大闭合 3.612e-6。两者最终状态最大 log 变化 `1.906e-4 <= 1e-3`、观测量最大相对差 `1.907e-4 <= 1e-2`；周期减少 `80.57×`、时间减少 `126.30×`。
- 原 WP1 严格解相对 Anderson 严格解最终状态 log 差 `1.946e-2`、观测量最大相对差 `1.965e-2`（peak gas temperature bulk 1133.25 vs 1155.52 K），超出对照容差 `1e-3/1e-2`；作为单周期容差对慢气体固定点不充分的诊断保留，不用于判定加速不一致。
- Cu gas：Anderson 48 周期严格收敛（施加 34、0 回退，最终分辨 log 变化 5.069e-5、闭合 5.805e-7）；未加速 8 周期有限预算诊断失败（末周期 log 变化 8.582e-2、闭合 9.315e-7），明确标记为诊断而非一致基线；完整未加速 Cu 固定点超出实际预算，严格固定点一致结论建立在 Al gas 完整续算上。
- 快状态积分抖动约 `1e-5`，不能用常规停止在 `1e-6` 单周期容差下直接收敛，必须显式续算钉住慢模态。

## 7. WP6 五类基准算例与数据分层

| 基准算例 | 模型 | 来源层 | 状态 | Te (eV) | ne (m⁻³) | 残差/最终 log |
|---|---|---|---|---|---|---|
| pure_ar_steady | ar_global_0d | evaluated_local | PASS | 2.76075 | 1.98560e17 | 5.52e-15 |
| ar_al_dcms_steady | ar_metal_dcms_mode_b | evaluated_local+mixed | PASS | 2.51811 | 7.64248e17 | 1.15e-14 |
| ar_cu_dcms_steady | ar_metal_dcms_mode_b | evaluated_local+mixed | PASS | 2.38912 | 6.43289e16 | 3.50e-14 |
| ar_al_hipims | ar_metal_hipims_irm_0d_two_zone | evaluated_local+mixed | PASS | — | — | 9.9324e-5（严格 WP1 all） |
| ar_cu_hipims | ar_metal_hipims_irm_0d_two_zone | evaluated_local+mixed | PASS | — | — | 8.0612e-5（严格 WP2 all） |

- 数据层严格分离：`evaluated_local`（本地受限 NIFS/IEEJ、NIFS ALADDIN、OPEN-ADAS 派生表仅从 gitignored `data_local` 加载）、`literature`（本地 Gudmundsson/Raadu/Bogaerts 来源）、`theoretical`（公开 Ali & Stone 2008 BEB Ar* 逐级电离 Maxwell 速率表，1 eV=1.36442e-15、2 eV=1.60538e-14 m³/s）、`synthetic`（仅回归，不混入这五类真实数据基准）；`all_layers_separated=true`。
- 本地数据源扫描：14 个可用源、0 个声明缺失、0 个新摄取；未找到可追溯 evaluated Ar* 猝灭/Penning、Cu 高能级跃迁速率与完整 Al 分辨网络数据，缺口显式 BLOCKED（`P16C-WP6-EVALUATED-DATA-GAPS-01`）；不以理论/本地有效层冒充 evaluated，不伪造速率/来源。

## 8. 证据与已知局限

- 公开证据：`results/phase16c/tables/` 下 WP1–WP6 摘要 JSON/CSV、`results/phase16c/states/` 验收标准状态、`results/phase16c/phase16c_report.md`、`phase16c_validation_summary.json`、`tables/evidence_hashes.csv`；`data_local/phase16c/`（周期解缓存、WP2 失败状态/诊断缓存、WP5 续算/加速检查点）保持 gitignored，未进入公开证据。
- 已知局限：动态气体/Ar* /Penning/双群参数为显式未标定有效假设；严格 published-fit 全周期 Cu 可信仍未建立；Ar* 能量回流与 Penning 电子动能注入限制显式保留；resolved Cu 2P 为 QSS；Cu `two_group` 在严格门禁下 80 周期未收敛并保留失败诊断；WP3 探索性敏感性出现运行时警告（见 §4）；慢气体单周期容差不能唯一钉住固定点（约 1.9% 偏移，需续算或以固定点容差对照），快状态积分抖动下限约 `1e-5`；evaluated Ar* 猝灭/Penning、Cu 高能级跃迁与完整 Al 分辨网络数据缺口仍 BLOCKED；器件级验证、PIC-MCC/磁控几何、Ar* 光谱映射、ArSpecTwin 运行期依赖与 B 线 UI 修改均未进行。
- 未降低密度/Te 下限、加热系数、验收阈值或门禁；未伪造数据、速率、收敛或来源。

## 9. 工程质量记录

- 最终验证运行：`.venv/Scripts/python.exe scripts/run_phase16c_validation.py --require-local-data` → exit 0，gate `PARTIAL_PASS_SCIENTIFIC_KERNEL_WITH_EXPLICIT_BLOCKED_DATA_AND_DEVICE_GAPS`，13 检查 = **12 PASS / 0 FAIL / 1 BLOCKED**（`P16C-WP6-EVALUATED-DATA-GAPS-01`）；分阶段耗时 WP1 27.9 s、WP2 101.9 s、WP3 121.2 s、WP4 0.1 s、WP5 50.4 s、WP6 6.3 s，随后重新组装报告/摘要/证据哈希。WP2 `two_group` 通过指纹校验的失败诊断缓存复用（`failure_diagnostic_reused=true`，2 次尝试、记录耗时 1523.5 s），未重算未伪造收敛；证据哈希表 23 行全部与文件字节/ SHA-256 一致。
- `.venv/Scripts/python.exe -m pytest -o addopts="" -q` → **324 passed, 8 warnings in 80.80s**（8 warnings 为 `tests/data/test_external_sources.py` 既有 `RateIntegrationWarning`）。
- `.venv/Scripts/python.exe -m ruff check src tests scripts` → All checks passed!
- `.venv/Scripts/python.exe -m compileall -q src tests scripts` → OK。
- `PYTHONPATH=src .venv/Scripts/python.exe -m pvdplasmatwin.cli validate-state results/phase16c/states/cu_case1_periodic_all/plasma_state.json` → exit 0，`schema_version=0.2.0`、`mode=B`、31 时间点、IR/bulk 两区、规范物种含有效池 `Ar*`、动态气体/双群/物种总量/能级与可信度字段完整。
- 卫生检查：公开证据无本机绝对路径（`P16C-EVIDENCE-PATHS-01` PASS）；`git diff -- src/pvdplasmatwin/app/unified_workbench.py` 为空（未修改 B 线 UI）；未修改 ArSpecTwin 或 `legacy/`；`data_local/` 保持 gitignored 未入库；`git diff --check` 无空白错误。
- 状态 manifest 写入固定 LF 换行（`newline="\n"`），避免 Windows CRLF 在提交规范化后与公开证据 SHA-256 不一致；WP4 重新导出后 `results/phase16c` 无 CRLF 文件，证据哈希表 23 行重新校验一致。
- 本次收尾未降低密度/Te 下限、加热系数、验收阈值或门禁，未伪造数据、速率、收敛或来源。
