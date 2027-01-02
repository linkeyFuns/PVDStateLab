# 快速开始（安装、CLI、Workbench 与只读外部光谱消费）

更新：2027-01-02（Phase 16C 平台）。适用于 Python 3.11+；在 Python 3.11/3.12/3.13 上由 CI 验证。所有命令默认在仓库根目录执行；`python` 指目标虚拟环境解释器。

## 1. 安装

### 源码可编辑安装（开发/完整脚本与本地数据）

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate; Windows PowerShell: .venv\Scripts\Activate.ps1
.venv/Scripts/python.exe -m pip install --upgrade pip
.venv/Scripts/python.exe -m pip install -e ".[dev]"
```

### wheel 隔离安装（平台使用）

```bash
python -m pip wheel . --no-deps -w dist-wheel
python -m venv /tmp/pvdpt-venv
/tmp/pvdpt-venv/bin/python -m pip install dist-wheel/pvdplasmatwin-0.2.0-py3-none-any.whl
/tmp/pvdpt-venv/bin/pvdplasmatwin info
```

wheel 内含四个标准算例的配置 JSON（`pvdplasmatwin.data.standard_cases`），安装后可直接运行 `pvdplasmatwin standard-cases`。独立只读外部消费脚本 `scripts/arspec_fixed_charge_state_consumer.py` 位于源码仓库；在 wheel 环境使用 `external_consumer` 时请通过 `--consumer-script /path/to/scripts/arspec_fixed_charge_state_consumer.py`（或后端配置 `consumer_script`）显式指定（需要 ArSpecTwin 环境的 Python 与本地资产，见第 5 节）。

## 2. 最小验证

```bash
pvdplasmatwin info
pvdplasmatwin demo-state --output /tmp/pvdpt_state.json
pvdplasmatwin validate-state /tmp/pvdpt_state.json
python -m pytest -q                                  # 开发环境
python scripts/run_phase16c_validation.py            # Phase 16C 公开证据
python scripts/run_phase16c_standard_cases.py --backend contract_test
```

`demo-state` 是 `demo_only` 合成占位状态，不是物理放电结果。Phase 16C 验证脚本默认只在公开仓库写出 `results/phase16c/` 派生证据；真实受限/外部谱仅在本地 `data_local/`。

## 3. 四个标准算例（Phase 16C）

```bash
pvdplasmatwin standard-cases \
  --output-dir out/standard_cases \
  --backend contract_test \
  --summary-out out/standard_cases/summary.json

# 只运行 HiPIMS 周期算例并写出 122 条记录/CSV
pvdplasmatwin standard-cases \
  --output-dir out/hipims_case \
  --case-id ar_al_hipims_trapezoid \
  --backend contract_test
```

算例：`pure_ar_steady`、`ar_al_dcms_mode_b`、`ar_cu_dcms_mode_b`（三者稳态 DC：`complete_period=false`、脉冲积分不适用、稳态时间平均可用）与 `ar_al_hipims_trapezoid`（周期 `0.001 s`，61 点×IR/bulk 双区=122 条记录，`complete_period=true`、梯形脉冲积分、区域权重 `IR=0.25/bulk=0.75`）。默认 `contract_test` 是**显式非物理协议测试后端**（`physical_spectrum=false`），用于无需外部环境即可复跑端到端流程。

每个算例目录含 `state/plasma_state.json`、`spectra/arspec_request.json`、`spectra/pipeline_result.json`、逐记录 `spectra/records/record_*.json` 与四个 CSV（分区/空间加权 × 时间分辨/脉冲积分）。

## 4. 自定义状态光谱流水线

```bash
pvdplasmatwin spectral-run \
  --state out/standard_cases/ar_al_hipims_trapezoid/state/plasma_state.json \
  --output-dir out/custom_spectrum \
  --backend contract_test \
  --request-id quickstart-demo \
  --created-utc 2027-01-02T00:00:00Z \
  --time-indices 0 1 2 3 \
  --zone-ids IR bulk \
  --zone-weights-json '{"IR":0.25,"bulk":0.75}' \
  --no-transitions
```

- 普通瞬态或未选择全部时间索引时不产生完整周期标签（`periodicity.complete_period=false` 并给出原因）；只有显式、一致周期元数据和全网格选择才允许脉冲积分。
- `--eedf-policy` 可选 `auto_strict`（默认）、`acknowledged_mean_temperature_approximation`、`require_tabulated_eedf`、`require_two_group_effective`；平均温度近似与真实表格 EEDF/双群支持严格区分，不会静默忽略电子群。
- 其他参数：`--temperature-policy`、`--min-nm`、`--max-nm`、`--los-m`、`--target-tolerance`、`--request-id`、`--created-utc`。

## 5. 只读外部 ArSpecTwin 光谱消费（本地环境）

本仓库不导入、不修改 ArSpecTwin 仓库；`external_consumer` 以子进程调用独立消费脚本，脚本由 ArSpecTwin 的 Python 环境只读执行：

```bash
pvdplasmatwin spectral-run \
  --state out/periodic_dual_zone/plasma_state.json \
  --output-dir data_local/phase16c/my_spectrum \
  --backend external_consumer \
  --model-id <declared_model_id> \
  --python-executable <arspectwin_python> \
  --asset-root <arspectwin_asset_root> \
  --arspectwin-src <arspectwin_src_for_fingerprint> \
  --consumer-script scripts/arspec_fixed_charge_state_consumer.py \
  --cache-dir data_local/phase16c/consumer_cache \
  --eedf-policy auto_strict \
  --temperature-policy continuous_upsilon_logte_v1 \
  --time-indices 1 2 --zone-ids IR bulk --zone-weights-json '{"IR":0.25,"bulk":0.75}' \
  --min-nm 300 --max-nm 900 --los-m 0.05
```

- 超出外部数据集声明适用域（例如连续 Te 域 `[1.0, 4.5] eV`）会被显式拒绝；不会静默裁剪或外推。真实物理谱、完整本地状态与缓存应放在 gitignored `data_local/`，不提交公开仓库。
- 响应中的请求身份、数据版本、指纹（包代码/模型资产/外部代码/配置/消费脚本）、EEDF 协议与光谱适用域都会被严格校验；指纹不一致视为陈旧结果并拒绝/重算。
- 只产生 Ar I/Ar II 固定电荷态光谱与真实混合背景电荷账本；不构建金属 CR/Al/Cu 谱线、不把有效 `Ar*` 映射真实能级。

## 6. Phase 16A 周期交接文件适配

```bash
pvdplasmatwin spectral-aline-handoff \
  --handoff <phase16a_periodic_handoff.json> \
  --output-dir data_local/phase16c/aline_subset \
  --backend contract_test \
  --time-indices 1 2 --zone-ids IR bulk \
  --save-state \
  --summary-out data_local/phase16c/aline_subset_summary.json
```

`--save-state` 保存统一 v0.2 状态（`plasma_state.json`/NPZ）。将 `--backend` 换为 `external_consumer` 并给出第 5 节外部配置即得真实外部物理谱；完整周期若含域外样本会被整体拒绝。

## 7. 批量任务与 Workbench

```bash
pvdplasmatwin batch-validate --spec examples/spectral/batch_example_v0.1.json
pvdplasmatwin batch-run --spec examples/spectral/batch_example_v0.1.json --output-dir out/batch
pvdplasmatwin batch-status --output-dir out/batch
pvdplasmatwin app        # 或: python -m pvdplasmatwin.cli app / streamlit run app.py
```

Workbench 六模块：`设备与工况 / 物理求解 / 等离子体状态 / 工况空间 / 虚拟光谱 / 验证与数据`。批量任务失败后可修复规范并使用“重试失败任务”；状态模块支持元数据预览与 JSON/NPZ/ZIP 导出、Te/ne 演化图；虚拟光谱模块提供 EEDF 策略、周期性/脉冲显示、诊断谱线图与完整下载。详见 [workbench.md](workbench.md)。

## 8. 数据与许可边界

- 内置速率/靶参数/波形/观测/标准算例均为合成基准，非真实装置数据。
- 受限真实数据（LXCat Puech、NIFS/IEEJ、NIFS ALADDIN、OPEN-ADAS ADF04 raw 等）仅可放 gitignored `data_local/` 并通过 manifest/本地摄取脚本显式加载；不得提交公开仓库或本机绝对路径。
- 所有外部光谱结果均为模型假设/协议范围，非实验或器件级验证；器件级物理验证保持 BLOCKED。项目代码 MIT，第三方数据边界见 [THIRD_PARTY_DATA.md](../THIRD_PARTY_DATA.md)。

## 9. 常见问题

- **`external_consumer` 报 `PrerequisiteError`/路径缺失**：确认 `--python-executable`、`--asset-root`、`--arspectwin-src`、`--consumer-script` 显式存在且为只读访问；wheel 安装时务必显式传 `--consumer-script`。
- **外部消费被拒绝（适用域外）**：状态 Te/ne 超出模型数据集声明的 `validity_domain`；选择域内子集或将完整周期标记为 BLOCKED，不修改域声明/不静默裁剪。
- **`auto_strict` 拒绝含电子群的请求**：状态含 `electron_groups` 但缺少真实分布消费记录；提供真实 EEDF/双群支持，或显式选择 `acknowledged_mean_temperature_approximation` 并理解其仅为平均温度近似。
- **缓存未命中/旧谱不复用**：缓存键含请求内容哈希、模型资产/外部代码/包代码/配置/消费脚本指纹；任一内容变化会自然重跑。若仍异常，检查是否有外部服务/资产在运行中被替换。
