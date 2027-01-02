# 统一科研工作台（Phase 6 界面 / Phase 16B 六模块 / Phase 16C 平台增强）

- 入口：`python -m pvdplasmatwin.cli app` 或 `streamlit run app.py`
- 实现：`src/pvdplasmatwin/app/streamlit_app.py`（路由 + Phase 1 兼容页面）、`src/pvdplasmatwin/app/unified_workbench.py`
- 后端：`discharge/`、`surface/`、`workflows.py`、`analysis.py`、`interop.py`、`spectral_pipeline.py`、`spectral_consistency.py`、`batch.py`、`standard_cases.py`、`fingerprints.py`、`periodicity.py`、`capabilities.py`、`data/`；前端不复制物理公式，不连接真实设备、不做自动控制或闭环。

## 页面与全局侧栏

侧栏顶部“工作空间”可在 **纯 Ar 全局模型（Phase 1 兼容）** 与 **统一科研工作台（Phase 6 界面 / Phase 16B/16C 六模块）** 间切换；Phase 1 兼容页面保持既有控件/行为。

统一工作台侧栏（所有模块共享）：

- 数据资产来源：内置合成基准（显式 synthetic）或本地 manifest（Ar 速率/金属速率/靶参数，路径可选，支持 `allow_restricted_local`）；
- 靶材元素（Al/Cu）、设备几何/工作气压/气温/储气交换/金属损失/边心比等参数（以 SI 输入并转换为内部 SI）；
- 实时显示数据来源与综合可信度状态（如 `synthetic_benchmark` / `mixed_synthetic_external_sources`）；
- 明确标注不连接真实设备。

## 六个顶层模块

1. **设备与工况**
   - 展示侧栏设备配置（JSON）与数据资产/综合可信度状态；
   - 加载并运行标准化工况配置 JSON（调用真实后端 `run_condition_config`），可选输出目录；
   - 结果保存在会话 `unified_condition_state`（PlasmaState v0.2，`mode`/schema 摘要），供“等离子体状态”和“虚拟光谱”模块直接使用。
2. **物理求解**（嵌套四个真实后端子页）
   - **纯 Ar**：模式 A/B 稳态、瞬态保持、功率/气压扫描，调用 `solve_steady`/`simulate_transient`/`run_steady_scan` 并导出状态；
   - **DCMS**：模式 B（V/I/η/等离子体势）或模式 A 稳态、电压扫描与瞬态，调用 `build_mode_b_model`/`solve_steady_metal`/`run_metal_voltage_scan`/`simulate_metal_transient`；显示 Bohm/输入电流诊断比与靶电流闭合说明；
   - **HiPIMS**：波形来源可选参数化梯形脉冲（合成）或 CSV 波形导入（显式时间单位/极性/端点/异常值/重采样策略）；调用 `HipimsIrmModel`/`solve_periodic_hipims`/导出；显示收敛周期、峰值 Te/ne、闭合误差、速率域内比例与时间序列线图；包含 Phase 15 综合耦合折叠面板（动态中性气体/Ar*+Penning/双群电子）、延拓与 checkpoint 控件；
   - **Berg 反应溅射**：案例/流量/分支/耦合放电参数；计算迟滞分支、折叠与根（`compute_steady_branch`/`find_steady_states`）及双向耦合（`solve_coupled_plasma_surface`）。
3. **等离子体状态**（嵌套两个子页）
   - **状态演化**：对会话中已生成的 PlasmaState（纯 Ar/DCMS/HiPIMS/Berg 耦合/统一工况）调用 `analysis.analyze_state_species_evolution` 做表格式演化/份额分析；Phase 16C 增加演化选择框与 Te/ne 诊断图（真实状态数据，Streamlit 线图）；
   - **导出与校验**：展示状态元数据预览（schema/语义版本/周期性元数据/警告）、下载最新 PlasmaState JSON/NPZ 及包含 manifest/数组/请求的 ZIP 打包；执行 `save_plasma_state`→`load_plasma_state` 回读校验；生成并下载 `arspec_cr_request v0.2` 文件（`Ar*` 明确排除于光谱能级之外）。
4. **工况空间**
   - 批量工况任务编排：加载批量规范 JSON（默认 `examples/spectral/batch_example_v0.1.json`）、输出目录、缓存/断点续跑（resume）、仅运行任务列表、最大重试次数覆盖；
   - 按钮分别校验规范/兼容性（`validate_batch_spec` + `check_batch_compatibility`）、运行批量任务（`run_batch`）、刷新持久化状态（`load_batch_status`）；
   - 展示校验/兼容结果与每任务状态/尝试次数/错误表、缓存命中情况；真实后端支持 `condition`/`spectral` 任务、依赖排序、确定性缓存（含内容/代码/配置指纹）、失败恢复与 `PrerequisiteError`/`DependencyFailed` 显式分类；Phase 16C 增加“重试失败任务”按钮（`btn_unified_batch_retry_failed`），修复规范后仅重跑失败任务，全部成功后按钮禁用；
   - 保留 Berg 合成协议参数反演 + 留出验证（`surface.inference`），显示秩/条件数/reduced χ² 与参数表，并明确合成基准演示。
5. **虚拟光谱**
   - 状态来源默认当前会话已导出的 PlasmaState（可选纯 Ar/DCMS/HiPIMS/Berg 耦合/统一工况），或 PlasmaState JSON 文件路径；
   - 光谱后端：`contract_test`（显式标注合成协议测试谱，非物理谱）、`precomputed`（响应目录/路径，按请求身份精确匹配）、`external_consumer`（模型 ID、外部 Python、asset root、可选 ArSpecTwin src/独立消费脚本/缓存目录；子进程只读消费，不导入也不修改 ArSpecTwin）；
   - 可设固定 `request_id`/`created_utc`、时间索引、区域 ID、区域权重 JSON、逐跃迁聚合与输出目录；Phase 16C 增加外部消费 EEDF 策略选择（`auto_strict`/`acknowledged_mean_temperature_approximation`/`require_tabulated_eedf`/`require_two_group_effective`）、温度策略/波长范围/LOS/目标容差；
   - 调用 `run_spectral_pipeline`，展示校验通过/记录数/最大准中性误差/物理光谱标记、请求身份哈希、指纹/EEDF 协议摘要、后端限制、时间索引/区域/归一化权重/积分方法/严格周期性状态与脉冲适用性、分区与空间加权积分谱表、前 3 条诊断谱线图，并提供请求 JSON、pipeline JSON、四个 CSV 与 ZIP 打包下载按钮；`contract_test` 显示非物理警告。
6. **验证与数据**
   - 数据需求登记摘要/表、模型能力/适用域声明（可切换模型）、独立文献/物理验证阻塞状态；
   - Phase 15 综合物理与固定电荷态光谱验证摘要；
   - Phase 16B 验证摘要（gate/checks/failed/blocked 与 headline，读取 `results/phase16b/phase16b_validation_summary.json`）；
   - Phase 16C 验证摘要（gate/checks/failed/blocked/headline，读取 `results/phase16c/phase16c_validation_summary.json`）。

## 边界

- 所有内置默认数据为合成基准；示例/`contract_test` 光谱为协议测试，非物理或实验验证；没有真实设备连接、自动控制或闭环。
- 不构建金属 CR/Al-Cu 谱线，不把有效 `Ar*` 映射为真实光谱能级；混合背景保持真实 `ne` 与完整离子电荷账本。
- 普通瞬态/周期子集永不标记为完整周期；脉冲积分仅严格完整周期可用；平均温度近似与真实 EEDF/双群支持严格区分，不静默忽略电子群。
- 独立文献/物理验证门保持阻塞；器件级验证仍 BLOCKED。
- AppTest 测试：`tests/test_app.py`（Phase 1 兼容回归）、`tests/test_app_phase6.py`（DCMS/HiPIMS/Berg/导出校验）、`tests/test_phase16b_workbench_cli.py` 与 `tests/test_phase16c_workbench_cli.py`（六模块重组、批量/光谱真实后端、失败任务重试、导出/诊断图、CLI/UI 一致性）。

## 验证摘要入口

- Phase 6：`results/phase6_report.md`
- Phase 15：`results/phase15/phase15_validation_summary.json`
- Phase 16B：`results/phase16b/phase16b_validation_summary.json`、`results/phase16b/phase16b_report.md`、`results/phase16b/workbench_ui_inspection.json`
- Phase 16C：`results/phase16c/phase16c_validation_summary.json`、`results/phase16c/phase16c_report.md`、`results/phase16c/tables/wp6_workbench_cli_end_to_end.json`
