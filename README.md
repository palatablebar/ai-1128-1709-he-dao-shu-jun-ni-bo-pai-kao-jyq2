# 河道疏浚泥驳排靠

航务工班值班长用这套服务处理待决单据。为预计长占泊位的泥驳配作业班，避免交接积压。模型采用泊松广义线性回归，预估「预计占泊半小时数」，派工阶段执行「浅吃水驳须在适航潮窗内保留一点五小时操作时间」。水位复核待确认留置复核，原单号与版本保留在台账中。

交接班时登记缩班与卸载进度，签出交接单。已开工的船保留原泊位，估值把模型估值、同类实绩与当班已卸量合起来推断剩余占泊，并在后续班次为跨班作业留出班额。未开工的船尽量兑现原班次；赶潮船争同一班额时先占最后可行班次，绝不越过潮窗截止。缺当班进度的在靠船锁住原班额，不得提前释放。签发重试同内容返回原版本，晚到的进度只进后续版本，不改写已签交接单。

## 从样例单据走一遍

```sh
docker compose up -d --build --wait
docker compose exec -T app python -m bargebill.cli handover --budget 17 --shifts 4 --occupancy /tmp/occupancy.csv
docker compose exec -T app python -m bargebill.cli plan --summary
docker compose exec -T app pytest -q
```

打开 [业务工作台](http://127.0.0.1:19748/)。按班额和班次数重算交接，选一张单据登记进度（缩班、已卸量或完工），查看各班占额与改排依据，核对签出结果和 CSV。

## 接口

| 路径 | 结果 |
| --- | --- |
| `GET /healthz` | 进程状态、可见单据和登记版本 |
| `GET /api/inbox` | 来源摘要、冲突隔离行和迟到排除统计 |
| `POST /api/inbox/check` | 校验外部 CSV 文本，返回可接受和隔离数量 |
| `GET /api/plan?budget=0` | 零额度演练，留置保留，合规单转候补 |
| `GET /api/tickets/{key}` | 业务读数、点时版本、模型估值和退回原因 |
| `GET /api/model/backcheck` | 留出窗与历史中位数或正例率基线对照 |
| `GET /api/plan.csv` | 导出全量去向 |
| `POST /api/releases` | 提交 `budget`、`document`、`expected_version`、`operator` 签发 |
| `GET /api/releases/{version}` | 固定版本的完整计划 |
| `GET /api/handover?budget=&shift_count=` | 交接单预览：行去向、各班占额、改排依据、进度时点 |
| `POST /api/handovers` | 提交 `budget`、`shift_count`、`document`、`expected_version`、`operator` 签出交接单 |
| `GET /api/handovers/{version}` | 固定版本的交接单 |
| `GET /api/handovers/{version}/occupancy` | 该版各班占额与改排依据 |
| `GET /api/handovers/compare?before=&after=` | 两版交接单的占额与去向对比 |
| `GET/POST /api/progress` | 当班进度时点快照 / 追加一条缩班或卸载登记 |
| `POST /api/progress/check` | 校验外部进度 CSV 文本 |
| `GET /api/handover.csv` · `/api/handover/occupancy.csv` | 导出交接单 / 各班占额 |

[数据与模型约定](docs/SPEC.md) · [模块与边界](docs/DEPTH.md) · [运行和签发](docs/OPERATIONS.md) · [样例数据](sample_data/README.md)。
