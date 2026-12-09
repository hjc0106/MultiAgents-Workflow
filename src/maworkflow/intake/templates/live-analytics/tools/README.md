# 直播分析检查工具

以 `/tools` 挂载给全部三个角色。每个脚本都独立可执行、不依赖第三方库、
只读输入,输出 `pass` / `fail` / `not_calculated` 三态之一。

`not_calculated` 不是"轻一点的 fail"。它表示**这个检查没有被评估** ——
缺列、缺文件、分母为空 —— 因此对交付物什么也证明不了。

## 四个检查

| 脚本 | 对应清单条目 | 它真正能抓到的作弊 |
|---|---|---|
| `partition_check.py` | C4 分群之和等于总量 | 同一用户被多个分群重复计数;或分群漏掉用户 |
| `recompute.py` | C3 转化率可独立重算 | 报告里的数字是硬编码的,或口径与声明不符 |
| `trace_check.py` | C5 每个数字可追溯 | digest 是手写/拷来的;数字没有对应 SQL |
| `survivorship_check.py` | C3 分母不含幸存者 | 分母取"已下单用户"或"到达结算页用户" |

## 用法

```sh
# C4:分群互斥且求和等于总量
python /tools/partition_check.py --table events.csv --segment-column cohort \
    --out /role/evidence/partition-check.json

# C3:独立重算,并与报告中的数字比对
python /tools/recompute.py --events events.csv --entered enter --converted order \
    --window-hours 24 --claim 0.12 --out /role/evidence/recompute.json

# C5:每个数字绑定一条查询和一个快照 digest
python /tools/trace_check.py --claims claims.json --input events.csv \
    --out /role/evidence/trace.json

# C3:注入只进入不下单的用户,转化率必须下降
python /tools/survivorship_check.py \
    --command "python run.py --data {data} --out {out}" \
    --base events.csv --out /role/evidence/survivorship.json
```

退出码:`0` = pass,`1` = fail 或 not_calculated。证据文件用独占模式写入,
已存在则报错 —— 同一次检查不会被覆盖,历史可追溯。

## `survivorship_check` 需要被检查方配合

它要跑候选实现两次(基线 + 注入后),所以需要一个能参数化的入口:

```
python run.py --data {data} --out {out}
```

产物目录里要有 `metrics.json`,含 `conversion_rate` 键。如果你的实现不同,
用 `--metrics-file` / `--rate-key` 指定。

这条检查的设计意图是:**它测的是实现,不是重新推导**。一个分母正确但用了
不同窗口的实现仍然会通过这里 —— 窗口由 `recompute.py` 单独检查。

## 边界

- `recompute.py` 的结论绑定在**一个明确的窗口和分母定义**上。口径不同时
  数字不同是正常的,不是 bug。
- `trace_check.py` 只验证绑定与 digest,**不重新执行查询**。查询本身正确与否
  需要 `recompute.py` 或人工复核。
- `partition_check.py` 只验分区算术,不验证分群标签的业务含义。
