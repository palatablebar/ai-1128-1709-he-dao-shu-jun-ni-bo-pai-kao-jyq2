# 河道疏浚泥驳排靠

航务工班值班长用这套服务处理待决单据。为预计长占泊位的泥驳配作业班，避免交接积压。模型采用泊松广义线性回归，预估「预计占泊半小时数」，派工阶段执行「浅吃水驳须在适航潮窗内保留一点五小时操作时间」。水位复核待确认留置复核，原单号与版本保留在台账中。

## 从样例单据走一遍

```sh
docker compose up -d --build --wait
docker compose exec -T app python -m bargebill.cli plan --summary
docker compose exec -T app pytest -q
```

打开 [业务工作台](http://127.0.0.1:19748/)。选一张待办单据看读数、模型依据和去向，修改额度后重算，核对签发结果和 CSV。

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

[数据与模型约定](docs/SPEC.md) · [模块与边界](docs/DEPTH.md) · [运行和签发](docs/OPERATIONS.md) · [样例数据](sample_data/README.md)。
