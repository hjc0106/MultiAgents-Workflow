# 共享约束工具

当某个布尔或数值条件**有争议**时,不要靠争论,把它编码成谓词,让求解器给结论,
再用实际测试复现。

## 安装

```sh
python -m pip install "multiagents-workflow[constraints]"   # 提供 z3-solver
```

运行脚本时:`PYTHONPATH=/constraint-tools python /role/check_xxx.py`

## 定义

放在受信的 `/role/*.py` 里,用 `path.py::symbol` 引用。

```python
from z3 import And, Real, RealVal
from constraints import Proposition

latency_s = Real('latency_s')

observed = Proposition(
    '观测到的 p99 延迟在 800ms 与 1.2s 之间',
    '在测试负载下',                                  # applies_when,描述性
    ('observation:measurements/p99.json',),          # source_refs,必需
    ('api:checkout',),                               # object_refs
    '1',                                             # version
    And(latency_s >= RealVal('0.8'), latency_s <= RealVal('1.2')),
)

required = Proposition(
    'p99 延迟必须不高于 1s',
    '在验收负载下',
    ('requirement:input/task.md#slo',),
    ('api:checkout',),
    '1',
    latency_s <= RealVal('1.0'),
)
```

## 检查

```python
from constraints import candidate_digest_from, check_consistency, find_counterexample, save_evidence

digest = candidate_digest_from('/candidate-binding.json')

save_evidence(
    check_consistency(['/role/latency.py::observed', '/role/latency.py::required'],
                      candidate_digest=digest),
    '/role/evidence/consistency.json')

save_evidence(
    find_counterexample(['/role/latency.py::observed'],
                        '/role/latency.py::required',
                        candidate_digest=digest),
    '/role/evidence/counterexample.json')
```

## 结果含义

| 结果 | 一致性检查 | 反例搜索 |
|---|---|---|
| `sat` | 条件可同时成立 | 找到了模型反例 → 去实际测试里复现它 |
| `unsat` | 条件冲突 | 在所编码前提下不存在反例 |
| `inconsistent_premises` | — | 前提自相矛盾,先修前提 |
| `unknown` / `error` | 未决,看 reason | 未决,看 reason |

**求解器结论 ≠ 验收证据。** 它只说明「在这样编码的前提下」;
验收仍然需要实际运行的测试。两者分开报告。

## 什么时候不该用它

- 条件本身还在讨论(定义都没定下来)
- 条件依赖未声明的外部状态
- 争论的其实是「要不要这条要求」,而不是「条件是否成立」

前两种先把定义写清楚;第三种交给 Manager。
