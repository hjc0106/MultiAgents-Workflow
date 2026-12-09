# 直播用户行为分析包

通用三角色骨架 + 四个可执行的直播分析检查。

与 `generic-team` 的区别只有 `tools/`:四个脚本把清单里最容易糊弄的四条
变成机器可判定的东西。角色骨架仍然继承 `generic-team/roles/`,
不变量来自同一份来源。

## 直接使用

```sh
# 手写 spec(或从访谈拿到),用本预设渲染
python -c "
from maworkflow.intake import load
from maworkflow.intake.presets import render
render(load('spec.json'), 'my-team', preset='live-analytics')
"
maw my-team/config.json
```

## 从访谈进来

```sh
maw-intake interview.json --package my-team --preset live-analytics
```

## 工具

见 [tools/README.md](tools/README.md)。

| 脚本 | 抓什么 |
|---|---|
| `partition_check.py` | 分群重叠 / 求和不等 |
| `recompute.py` | 硬编码数字 / 口径不符 |
| `trace_check.py` | 伪造 digest / 无对应查询 |
| `survivorship_check.py` | 分母排除未转化用户 |

## 清单

[checklist-live-analytics.md](checklist-live-analytics.md) 是这一领域的一份
完整验收清单样例,可直接作为 Manager 的起点。
