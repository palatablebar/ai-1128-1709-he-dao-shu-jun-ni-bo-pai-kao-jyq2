# 模块与边界

领域 AI/ML / 传统ML。浅吃水驳须在适航潮窗内保留一点五小时操作时间。模型是泊松广义线性回归。

## 功能模块

| 模块 | 职责 | 子包 | 核心源码 | 独立验证 |
| --- | --- | --- | --- | --- |
| M1 | 单据接收与隔离 | barge_manifests | `src/bargebill/barge_manifests/service.py` `src/bargebill/barge_manifests/contracts.py` | `tests/test_barge_manifests.py` |
| M2 | 时点修订与回执切片 | tide_clearance | `src/bargebill/tide_clearance/service.py` `src/bargebill/tide_clearance/contracts.py` | `tests/test_tide_clearance.py` |
| M3 | 信号编码与样本分布 | dock_signals | `src/bargebill/dock_signals/service.py` `src/bargebill/dock_signals/contracts.py` | `tests/test_dock_signals.py` |
| M4 | 模型训练和单据估值 | mooring_poisson | `src/bargebill/mooring_poisson/service.py` `src/bargebill/mooring_poisson/contracts.py` | `tests/test_mooring_poisson.py` |
| M5 | 基线回验与拒识 | tide_replay | `src/bargebill/tide_replay/service.py` `src/bargebill/tide_replay/contracts.py` | `tests/test_tide_replay.py` |
| M6 | 工位和容量分派 | dock_sked | `src/bargebill/dock_sked/service.py` `src/bargebill/dock_sked/contracts.py` | `tests/test_dock_sked.py` |
| M7 | 渠道会计和历史效果回放 | dredge_balance | `src/bargebill/dredge_balance/service.py` `src/bargebill/dredge_balance/contracts.py` | `tests/test_dredge_balance.py` |
| M8 | 签发事务、重试与归档 | berth_register | `src/bargebill/berth_register/service.py` `src/bargebill/berth_register/contracts.py` | `tests/test_berth_register.py` |
| M9 | 当班进度、交接单与改排 | berth_handover | `src/bargebill/berth_handover/service.py` `src/bargebill/berth_handover/estimate.py` `src/bargebill/berth_handover/register.py` | `tests/test_berth_handover.py` `tests/test_handover_register.py` `tests/test_handover_http.py` |

## 边界复核

| 编号 | 业务或模型后果 | 处理位置 | 验证用例 |
| --- | --- | --- | --- |
| TRAP-31 | 非有限标签会污染拟合 | `src/bargebill/mooring_poisson/service.py` | `tests/test_mooring_poisson.py::test_trap_31_nonfinite_training_target_is_rejected` |
| TRAP-32 | 常量读数导致缩放除零 | `src/bargebill/dock_signals/service.py` | `tests/test_dock_signals.py::test_trap_32_constant_signal_keeps_nonzero_scale` |
| TRAP-37 | 缺失和真实中位数不可混成一类 | `src/bargebill/dock_signals/service.py` | `tests/test_dock_signals.py::test_trap_37_missing_flag_has_its_own_feature` |
| TRAP-41 | 未来修订污染当时计划 | `src/bargebill/tide_clearance/service.py` | `tests/test_tide_clearance.py::test_trap_41_future_revision_is_not_visible` |
| TRAP-42 | 未成熟标签进训练窗 | `src/bargebill/tide_clearance/service.py` | `tests/test_tide_clearance.py::test_trap_42_training_label_at_cutoff_is_mature` |
| TRAP-43 | 未知类别静默自动派工 | `src/bargebill/tide_replay/service.py` | `tests/test_tide_replay.py::test_trap_43_unknown_cohort_cannot_be_automatically_dispatched` |
| TRAP-44 | 空校准桶显示假零 | `src/bargebill/tide_replay/service.py` | `tests/test_tide_replay.py::test_trap_44_empty_reliability_bins_have_no_fake_zero` |
| TRAP-51 | 相同冻结窗重复拟合漂移 | `src/bargebill/mooring_poisson/service.py` | `tests/test_mooring_poisson.py::test_trap_51_retraining_same_frozen_window_is_reproducible` |
| TRAP-54 | 批推理顺序影响个单结果 | `src/bargebill/mooring_poisson/service.py` | `tests/test_mooring_poisson.py::test_trap_54_batch_order_does_not_change_a_forecast` |
| TRAP-19 | 裁决顺序随输入排序变化 | `src/bargebill/dock_sked/service.py` | `tests/test_dock_sked.py::test_trap_19_priority_is_order_independent` |
| TRAP-23 | 隔离窗边界被重复归档 | `src/bargebill/tide_clearance/service.py` | `tests/test_tide_clearance.py::test_trap_23_embargo_membership_is_half_open` |
| TRAP-26 | 旧版本覆盖签发 | `src/bargebill/berth_register/service.py` | `tests/test_berth_register.py::test_trap_26_stale_version_preserves_signed_document` |
| TRAP-61 | 缺进度在靠船提前释放班额 | `src/bargebill/berth_handover/estimate.py` | `tests/test_berth_handover.py::test_missing_progress_on_started_vessel_locks_original_quota` |
| TRAP-62 | 赶潮船错过最后可行班次 | `src/bargebill/berth_handover/service.py` | `tests/test_berth_handover.py::test_tide_critical_vessel_never_misses_last_feasible_shift` |
| TRAP-63 | 晚到进度改写已签交接单 | `src/bargebill/berth_handover/register.py` | `tests/test_handover_register.py::test_late_progress_cannot_rewrite_a_signed_sheet` |
| TRAP-64 | 重试签发重复入账 | `src/bargebill/berth_handover/register.py` | `tests/test_handover_register.py::test_retry_of_the_same_sheet_does_not_double_book` |
