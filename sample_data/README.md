# 模拟业务单据

`barge_manifests.csv` 保存河道疏浚泥驳排靠的历史和当前单。`tide_clearance_receipts.csv` 保存历史回执，当前单刻意没有真值。`shift_progress.csv` 保存当班缩班与卸载进度，含一条完工、一条缺读数以及一条接收晚于冻结时点的迟到登记。

样例含重复传输、同修订冲突、空读数、未来补录、迟到回执和新分类。`phase` 确定分区，`locked` 和 `clearance` 是受理状态。退回原因可由 `/api/inbox` 或 `inbox` 命令复查。进度样例的 `received_at` 晚于冻结时点时，只对之后重算可见，不回写已签交接单。
