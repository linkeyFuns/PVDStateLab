# 架构说明

## 1. 目标与非目标

**目标**：建立从 PVD 工艺/电学输入到等离子体状态的物理约束计算引擎，以版本化的 `PlasmaState` 作为唯一对外状态接口，使后续表面反应、数据同化、光谱协作与工艺优化都围绕同一状态定义展开。

**当前状态与非目标**：Phase 0–16C 已交付（Phase 1–5 合成基准范围；Phase 6 数值/软件与合成基准范围；Phase 7–15 模块级真实物理数据/独立基准/跨仓库固定电荷态光谱/自适应有效工况域；Phase 16B 软件/协议与六模块工作台范围；Phase 16C 软件平台/合成基准范围；器件级物理验证保持 **BLOCKED**）：Pure Ar、Ar–Al/Cu DCMS/模式 B、双区 HiPIMS IRM、Berg 反应溅射迁移与双向耦合、模式 C 合成多观测同化/UQ/受限域代理/工艺窗口优化、Phase 6 数据可信度/需求登记、物理闭合审查与能力声明、标准化设备/工况配置与 CSV 波形、统一 Streamlit 科研工作台、ArSpec CR 文件适配（无运行期依赖）；Phase 16B 增加 `PlasmaState v0.2` 加法契约（动态气体/双群电子/物种总量/已分辨能级子集）、固定电荷态光谱 v0.2 严格协议与混合 Ar–Al/Cu 电荷账本、多时间点双区光谱流水线、批量编排/缓存/恢复与 Workbench 六模块（无 ArSpecTwin 运行期依赖、无金属 CR）；Phase 16C 增加统一 v0.2 总量语义与 Phase 16A 交接迁移、EEDF/双群 `phase16c_v1` 严格消费协议、内容/代码/配置指纹与缓存失效、严格周期性元数据、四个标准算例与时间/区域/脉冲光谱流水线、Workbench 任务恢复/诊断图/导出增强及 CI/可安装性/快速开始（ADR-0019）。**非目标/后续独立任务**：器件级/实验验证与独立许可文献基准、真实材料/诊断数据、真实设备闭环、端到端黑箱代理、完整三维等离子体仿真、PIC-MCC、空间/鞘层分辨与磁控几何、第一性原理气体加热、详细 N/N₂ 等离子体化学与 N₂ CR/光谱、空间/亚表面表面动力学、脉冲分辨表面耦合、脉冲/反应溅射模式 C 同化、金属 CR/光谱（另立任务）、ArSpecTwin 运行期导入/修改仓库。

## 2. 分层与数据流

```text
工艺/设备/电学输入（配置、波形、工况）
              │
              ▼
┌─────────────────────────────────────────────┐
│ discharge/                                  │
│  chemistry / rate data / EEDF               │
│  power & electrical coupling                │
│  global model (Phase 1 Ar / Phase 2 metal) │
│  → two-zone HiPIMS IRM (Phase 3)            │
└─────────────────────────────────────────────┘
              │  写出
              ▼
┌─────────────────────────────────────────────┐
│ state/  PlasmaState v0.2（共享契约，只依赖 numpy）│
│  JSON manifest + NPZ arrays；兼容迁移 v0.1/v0.2 │
│  统一总量语义、周期性元数据、Phase 16A 交接适配 │
└─────────────────────────────────────────────┘
        │              │              │
        ▼              ▼              ▼
  visualization/   inference/    文件导出与互操作
  诊断与图表       反演/UQ/同化   arspec_cr_request v0.2
        │              │              │
        │              │              ▼
        │              │   spectral_pipeline/ + fingerprints.py + periodicity.py
        │              │   （contract_test / precomputed / external_consumer 子进程）
        │              │              │
        │              │   standard_cases.py（四标准算例） + batch.py
        │              │   （条件/光谱任务、内容指纹缓存、状态、恢复）
        │              │              │
        └──────────────┴──────────────┴──► app/ 与 cli.py（编排层，不写物理公式）
```

已实现/仍待扩展：

- `inference/`（Phase 2 已实现基础）：有界 NLS、SVD 秩/条件数/相关、轮廓似然、局部弹性与一阶 UQ、电学单源不可辨识反例；Phase 5 扩展到电学+OES 多源融合、代理辅助物理精修与工艺窗口。Phase 6 补充模型能力引用与可信度传播，不引入端到端黑箱。
- `surface/`（Phase 4，占位）：读取 `PlasmaState` 的离子通量/能量与气体密度，耦合反应溅射表面覆盖率，返回有效产额/气体消耗。
- 外部光谱/CR 协作（Phase 15/16B/16C）：通过版本化文件 `arspec_cr_request v0.2` 与 `arspec_fixed_charge_state_spectrum v0.2`，或用 `spectral_pipeline.py` 的 `external_consumer` 子进程只读调用独立消费脚本；不在本仓库 import 或修改 ArSpecTwin。`contract_test` 仅生成显式标注的合成协议测试谱；混合背景离子仅进入电荷账本与真实 `ne`，不求解金属 CR。Phase 16C 增加 EEDF/双群协议段 `phase16c_v1`、内容/代码/配置指纹（`fingerprints.py`）、严格周期性解析（`periodicity.py`）与 Phase 16A 周期交接只读适配（`interop.py`）。

## 3. 模块职责与依赖方向

| 模块 | 职责 | 允许依赖 | 不允许 |
|---|---|---|---|
| `pvdplasmatwin.state` | `PlasmaState v0.2`、`Zone`、`EEDF`、规范物种、统一总量语义校验/重算、周期性校验、JSON+NPZ I/O 与 v0.1/旧 v0.2 迁移 | numpy | scipy、Streamlit、ArSpecTwin、legacy |
| `pvdplasmatwin.discharge` | Phase 1 纯 Ar 全局模型；Phase 2 Ar–金属 DCMS/模式 B；Phase 3 双区 HiPIMS IRM、周期波形与周期求解器 | `state`、`data`、numpy/scipy/pandas | 直接写 UI、跨项目 import、在核心内静默裁剪越界状态 |
| `pvdplasmatwin.data` | 速率数据 manifest/哈希/许可校验、本地摄取、Maxwell 速率积分、合成 Ar/Al/Cu 速率与靶参数、数据治理 | numpy、`state` | 把受限原始数据放入公开仓库、把合成基准/合成靶参数当真实数据 |
| `pvdplasmatwin.surface` | Phase 4 Berg 反应溅射表面模型（参数/ODE/稳态折叠/动态扫描/反演）与 PlasmaState 双向耦合 | `state`、`discharge`、`inference`、numpy/scipy/pandas | 反向依赖 `app`、导入 legacy 或 ArSpecTwin |
| `pvdplasmatwin.inference` | Phase 2 有界 NLS/轮廓似然/SVD 可辨识性/局部 UQ/电学反例；Phase 5 模式 C 同化、Chebyshev 代理、工艺窗口优化 | 模型 callable、`discharge`/`surface` 公共接口、`state` | 把特定实验硬编码进核心、秩亏时输出伪唯一解、端到端黑箱替代物理 |
| `pvdplasmatwin.export` | W4/Phase 2/3/5/6：结果 → PlasmaState v0.1（模式 A/B/C、provenance/applicability/uncertainty）；Phase 6 增加数据可信度/能力声明/物理验证边界/便携 manifest 引用 | `state`、`discharge`、`data`、`capabilities` | 新物理闭合、外部 ArSpecTwin 调用 |
| `pvdplasmatwin.data` | 速率/靶 manifest/哈希/许可、本地摄取、Maxwell 积分、Phase 7 `external.py` LXCat/IEEJ/ALADDIN 解析与本地资产构建、CC BY 文献靶闭合、需求登记/Phase 7 状态、文献基准门 | numpy、`state` | 受限原始数据入库、合成数据标为真实物理类、伪造来源/文献 |
| `pvdplasmatwin.capabilities` | 机器可读模型能力/适用域/验证声明 | `data` manifest | 声称未做验证；隐去局限 |
| `pvdplasmatwin.workflows` | 标准化设备/工况配置与可复现 `run-case` 运行记录 | `data`、`discharge`、`surface`、`export` | 在前端重复物理公式；伪造运行记录 |
| `pvdplasmatwin.interop` | PlasmaState → `arspec_cr_request v0.2`（兼容 v0.1）独立文件适配、规范化请求身份哈希、完整离子电荷账本与 `eedf` 协议 `phase16c_v1`；Phase 16A 周期交接只读校验/转换到统一 v0.2 语义 | `state`、`fingerprints`、`periodicity` | 导入/调用 ArSpecTwin；把 Ar* 当真实光谱能级；伪造能级布居；删除背景离子账本 |
| `pvdplasmatwin.fingerprints` | 内容/代码/配置指纹（`pvdplasmatwin_content_fingerprints_v1`）：包代码、模型资产、外部 ArSpecTwin 代码、配置、消费脚本/请求/数据集哈希 | 标准库 | 导入/修改 ArSpecTwin；写死本机路径 |
| `pvdplasmatwin.periodicity` | 严格周期性元数据（`pvdplasmatwin_periodicity_metadata 0.1.0`）解析与完整周期判定（显式元数据 + 一致时间网格 + 全时间索引） | 标准库 | 从普通瞬态推断周期；把子集/未收敛周期标为完整周期 |
| `pvdplasmatwin.spectral_consistency` | 固定电荷态光谱 v0.2（兼容 v0.1）严格校验：非有限数、请求/响应身份、数据版本、适用域、约束/平衡残差与被替换平衡方程外部源汇区分、混合电荷账本、Phase 16C `eedf_protocol`/指纹扩展 | 标准库/`state`/`fingerprints` | 导入/修改 ArSpecTwin；把 `contract_test` 当物理谱；把混合背景误判为纯 Ar；静默忽略电子群 |
| `pvdplasmatwin.spectral_pipeline` | 多时间点/双区光谱流水线：请求构建、EEDF 策略调度、后端调度（`contract_test`/`precomputed`/`external_consumer` 子进程）、逐记录校验、时间分辨/空间加权/梯形脉冲积分聚合、指纹缓存与 CSV/JSON 产物 | `state`、`interop`、`spectral_consistency`、`fingerprints`、`periodicity`、标准库/子进程 | 导入/修改 ArSpecTwin；把有效 Ar* 映射真实能级；金属 CR；把子区间/部分周期标为完整周期 |
| `pvdplasmatwin.standard_cases` | Phase 16C 四标准算例：`pure_ar_steady`、`ar_al_dcms_mode_b`、`ar_cu_dcms_mode_b`、`ar_al_hipims_trapezoid`；真实放电后端 + 打包配置/区域权重 + 光谱流水线与汇总；A 线交接调用 | `workflows`、`spectral_pipeline`、`state`、`interop` | 伪造数据/物理谱；把 `contract_test` 当物理谱；修改物理方程 |
| `pvdplasmatwin.batch` | 配置化批量编排：条件/光谱任务规范、依赖/环检测、兼容/前提检查、含内容/代码/配置指纹的确定性缓存与产物完整性校验、原子状态、重试/恢复、选择性执行 | `workflows`、`spectral_pipeline`、`state`、`interop`、`capabilities`、`fingerprints` | 修改物理方程；伪造成功/缓存命中；复用陈旧指纹缓存；静默跳过前提缺失 |
| `pvdplasmatwin.analysis` | 时间/物种演化只读分析 | `state`、numpy/pandas | 修改物理状态 |
| `pvdplasmatwin.visualization` | W4：Plotly 图；Phase 1/2 matplotlib 报告图 | `discharge` 结果、plotly/matplotlib | 修改物理状态 |
| `pvdplasmatwin.app`、`cli.py` | 参数输入、调用核心、PlasmaState/CSV 导出；CLI 放电/配置/需求/能力/文献门/文件适配/光谱/批量命令；Phase 6 统一工作台（保留 Phase 1 兼容页；Phase 16B 六模块：设备与工况/物理求解/等离子体状态/工况空间/虚拟光谱/验证与数据） | 所有公共模块 | 重复实现物理公式、静默修正非法输入、设备连接/自动控制 |

**依赖规则**：

1. `state/` 是叶子模块，只依赖 numpy；任何模块都可以依赖它，它不依赖任何业务模块。
2. `discharge/` 只通过 `PlasmaState` 与外部交换结果；内部求解器可有自己的私有数据结构，但输出必须可无损转成 `PlasmaState`。
3. `legacy/` 与新主线完全隔离；新包不得 `import pvdstatelab` 或 `from legacy...`。
4. 任何阶段不得在 `pyproject.toml`、源码、测试中依赖或调用 ArSpecTwin（跨项目协作另立任务，仅版本化文件）。
5. 核心物理模块不得在 import 时要求 Streamlit；UI 只是薄编排层。

## 4. 当前目录

```text
src/pvdplasmatwin/
├── __init__.py          # 版本
├── __main__.py          # python -m pvdplasmatwin
├── cli.py               # info/rates/ingest-rates/global-*/metal-*/hipims-periodic/berg-*/run-case/validate-config/data-requirements/model-capabilities/literature-benchmarks/arspec-request/spectral-run/spectral-aline-handoff/standard-cases/batch-validate/batch-run/batch-status/app
├── capabilities.py      # Phase 6 模型能力/适用域声明
├── workflows.py         # Phase 6 设备/工况配置与可复现运行记录
├── interop.py           # Phase 6/16B/16C ArSpec CR v0.1/v0.2 适配、EEDF 协议、Phase 16A 交接转换（无运行期依赖）
├── fingerprints.py      # Phase 16C 内容/代码/配置指纹（pvdplasmatwin_content_fingerprints_v1）
├── periodicity.py       # Phase 16C 严格周期性元数据解析与完整周期判定
├── spectral_consistency.py  # Phase 15/16B/16C 固定电荷态光谱严格校验（v0.1/v0.2 + EEDF/指纹扩展）
├── spectral_pipeline.py # Phase 16B/16C 多时间点双区光谱流水线（三后端 + EEDF 策略 + 指纹 + 聚合 + CSV/JSON）
├── standard_cases.py    # Phase 16C 四个标准算例与 Phase 16A 交接光谱运行器
├── batch.py             # Phase 16B/16C 批量条件/光谱任务编排（指纹缓存/状态/恢复/兼容检查）
├── analysis.py          # Phase 6 时间/物种演化只读分析
├── state/
│   ├── species.py       # 规范物种 + 别名 + Phase 1 启用检查
│   ├── eedf.py          # EEDF 契约 + Maxwellian 构造
│   ├── plasma_state.py  # PlasmaState v0.2 / Zone / 统一总量语义 / 周期性校验
│   └── io.py            # JSON manifest + NPZ（含 v0.1/旧 v0.2 迁移）
├── export.py            # W4–6：模型结果 → PlasmaState（模式 A/B/C、统一语义、周期元数据、可信度/能力/便携来源）
├── discharge/           # Phase 1–3 模型/求解器；Phase 6 consistency.py/waveform_io.py；Phase 7 IRM Bohm 诊断
├── surface/             # Phase 4：parameters.py/berg.py/protocols.py/solver.py/inference.py/coupling.py
├── inference/           # Phase 2：least_squares.py/uq.py/electrical_identifiability.py；Phase 5：assimilation.py/surrogate.py/process_optimization.py
├── data/                # rates.py、ingest.py、external.py、metal_targets.py（含 literature power_law_fit/self-sputter）、credibility.py、requirements.py、benchmarks.py、manifests/、rates/、standard_cases/（打包标准算例配置）
├── visualization/       # figures.py（Plotly）；report_figs.py/phase2_figs.py/phase3_figs.py/phase4_figs.py/phase5_figs.py（matplotlib 报告图）
└── app/                 # W4–6：streamlit_app.py（路由 + Phase 1 兼容页）、unified_workbench.py（Phase 6/16B/16C 六模块统一科研工作台）
examples/                # 标准化 device/condition 配置（与打包 standard_cases 同步）、合成 CSV 波形样例与 Phase 16B 批量示例 examples/spectral/
app.py                   # Streamlit 根入口（Phase 1 四标签）
scripts/arspec_fixed_charge_state_consumer.py  # 独立只读固定电荷态光谱消费脚本（在外部 ArSpecTwin 环境子进程运行，本仓库不导入 ArSpecTwin；含 Phase 16C EEDF/指纹校验）
scripts/run_phase16c_validation.py / run_phase16c_standard_cases.py  # Phase 16C 平台验证与四标准算例运行器
```

## 5. 关键设计取舍

- **为什么选择 JSON manifest + NPZ 而不是单个 JSON**：时间/分区/物种数组可能较大；manifest 可读、可 diff、可记录来源与适用域，NPZ 高效且 `allow_pickle=False` 安全加载。
- **为什么数组统一为 `(n_times, n_zones)`**：稳态是 `(1, 1)` 的特例，Phase 3 的 IR/体区双区模型不需要更换 schema；同时避免一维数组在时间/分区之间的歧义。
- **为什么 `Ar*` 显式标记 `effective_lumped`**：全局模型的激发态损失与步进电离需要有效池，但它不是能级布居；接口层必须防止未来被误当作光谱输入。
- **为什么 Phase 1 不与 ArSpecTwin 耦合**：当前 ArSpecTwin 没有 `PlasmaState` 契约，且其 CR 入口只接受 `te_eV/ne_m3/total_ar_m3/...`；先独立完成纯 Ar 基准与契约，后续再以文件接口对接，避免两个项目互相锁死。Phase 15/16B 进一步以版本化 `arspec_cr_request v0.2`/响应校验及只读子进程消费保持无运行期依赖；`contract_test` 后端明确不是物理谱。
- **为什么 PlasmaState v0.2 采用纯加法**：Phase 15 动态中性气体/双群电子/物种总量不能用固定 `gas_temperature_K`/`gas_pressure_Pa` 或集总 `Ar*` 表达；新字段全部可选、v0.1 可迁移，避免破坏既有 Phase 1–15 导出与回归，同时保持 `state/` 只依赖 numpy（ADR-0018）。
- **为什么批处理缓存要求产物完整性校验**：任务结果可被外部修改或残留文件污染；确定性 cache key 加输出目录精确文件/目录索引与 SHA256 校验确保缓存命中可证明与当前任务输入一致，失败/前提缺失独立分类并支持修复后恢复。
- **为什么 Phase 16C 用语义版本而非再递增 schema 字段版本**：统一总量语义只改变既有可选字段的聚合口径并保持字段/单位/形状/序列化兼容；以 `PLASMA_STATE_SEMANTICS_VERSION` 与 manifest 声明区分新旧语义，旧 v0.2 仅在可识别旧式仅基态 Ar 总量时迁移并记录 provenance，已声明统一语义但总量不一致则拒绝，避免静默改写（ADR-0019）。
- **为什么周期性必须显式元数据且严格复核**：普通瞬态、未收敛周期、网格不匹配或时间索引子集若被误标为完整周期会污染脉冲积分；消费端重新解析元数据、时间跨度与全网格选择，不信任声明候选标签。
- **为什么指纹进入所有缓存键并逐条校验响应**：外部模型资产、ArSpecTwin 代码、消费脚本或配置内容变化后，旧谱不可复用；缓存/响应均要求指纹与本地重算一致，内容变化自然失效并重跑。
- **为什么标准算例配置打包进 wheel**：隔离安装环境没有仓库 `examples/` 目录时仍可通过 CLI 复跑四标准算例；打包副本与仓库示例通过测试字节级同步，避免两份配置漂移。
- **多 Agent 并行**：契约层冻结后，速率数据/manifest、全局模型核心、求解器/验证、CLI/UI 可以由不同 Agent 在独立目录并行；共享文件修改需走 ADR 与契约测试。
