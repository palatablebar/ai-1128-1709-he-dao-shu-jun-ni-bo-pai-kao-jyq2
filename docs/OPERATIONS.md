# 签发和排查

## 交接班

1. `GET /api/progress` 看当班已登记的缩班与卸载进度；`POST /api/progress` 追加一条现场登记，`POST /api/progress/check` 校验外部进度 CSV。`observed_at` 是现场发生点，`received_at` 是系统可用点；接收晚于观测的登记只对之后的重算可见。
2. `GET /api/handover?budget=17&shift_count=4` 获取交接单预览：`rows` 是每船去留，`shifts` 是各班占额（`scheduled_demand + reserved_demand + remaining = budget`），`replan` 给出改排依据与预占让位记录，`progress` 是读进度时点与迟到条数。
3. 按预览原样提交 `budget`、`shift_count` 和 `document`，把 `version` 填入 `expected_version`，`operator` 填当班签发人。同一份交接单重放返回原版本 `replay=true`，不重复入账；旧台账或改写内容返回 409 / 409。签发时刻固化为 `as_of`，之后才到达的进度不得改写已签交接单，只进入下一版本。
4. `GET /api/handovers/{version}/occupancy` 回读各班占额与改排依据，`GET /api/handovers/{version}` 读取不可变交接单，`GET /api/handovers/compare?before=1&after=2` 对比两版的占额与去向。
5. CSV：`GET /api/handover.csv` 导出交接单，`GET /api/handover/occupancy.csv` 导出各班占额。命令行对应 `python -m bargebill.cli handover --export /tmp/handover.csv --occupancy /tmp/occupancy.csv`、`progress --file ... --dry-run` 与 `sign-handover`。

在靠船保留原泊位；缺当班进度的在靠船锁住原班额（`early_release_blocked`）。卸载完工释放班额。跨班作业在后续班次留出班额，赶潮船要用最后可行班次时可收回可后移的保留或后移还能赶上的船，绝不越过最后可行班次。

## 单据签发

1. `GET /api/inbox` 确认隔离原因，`GET /api/model/backcheck` 检查历史表现。
2. `GET /api/plan` 获取待签发计划。在候补和留置中抽查单据去向，核对 `opening = used + remaining + reserved`。
3. 按预览内容原样提交 `budget` 和 `document`，把读到的登记 `version` 填入 `expected_version`。`operator` 填当班签发人。重新提交同一份计划返回原版本和 `replay=true`，使用旧台账请求签发另一份计划返回 409。
4. `GET /api/releases/版本号` 读取实际落库结果。生成 CSV 可用 `docker compose exec -T app python -m bargebill.cli plan --export /tmp/plan.csv`。导出包含签发范围外的候补和留置行。
5. `docker compose down` 停止服务。卷 `register` 保留签发版本，本地服务监听环回地址，适合演练和评测。
