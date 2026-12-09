# 需求访谈(Intake)

在团队开跑**之前**,由一个产品经理角色和人对话,把"我想要"变成"三个 agent 能无歧义执行的规格"。

```
人 ──对话──▶ PM agent ──▶ spec.json ──渲染──▶ 团队包 ──▶ maw runner
                              │                    │
                        结构化领域描述        三份 SKILL.md + phase.json + config.json
```

## 为什么它不是第四个运行时角色

现有 `Team` 的设计前提是无人值守、`wall_seconds` 硬预算、三角色并行跑屏障。
中间插一个要等人类回话的角色会把调度卡死。而访谈发生在**开跑之前**,
结束后产出的是一个普通团队包,和手写的完全一样。

## 为什么 PM 不直接写 SKILL.md

如果 PM 直接写 SKILL.md,它就能顺手把这些防线删掉:

- 没跑的检查记为"未验证"而不是 pass
- 不得弱化原始条件
- 不得从沉默推断通过
- 不得修改冻结候选

所以 PM 只填一个**结构化 schema**(`spec.json`),渲染器把它和
**不变量区块**拼起来。不变量从 `templates/generic-team/` 里逐字提取,
PM 改不到。渲染完还会再校验一次(`check_invariants`)。

## 跑

```sh
# 1. 准备访谈配置
cp src/maworkflow/intake/templates/interview.json ./interview.json
#    改 root / public

# 2. 访谈(--preset 选领域包,默认 generic-team)
maw-intake ./interview.json --package ./my-team --preset live-analytics

# 3. 人审一遍生成的 my-team/
#    —— 特别是 roles/*/SKILL.md 的"你在这个任务中的位置"和"检查"

# 4. 改 config.json 的 root,然后跑
maw ./my-team/config.json
```

`maw-intake` 退出码:`0` = 拿到 ready 的规格;`1` = 中止、阻塞或轮次用尽。

## 领域包(presets)

| 预设 | 内容 |
|---|---|
| `generic-team` | 纯骨架,无领域工具 |
| `live-analytics` | 角色骨架 + 四个可执行的直播分析检查 |

预设可以只提供 `tools/`,角色骨架自动继承 `generic-team`。
不加 `--preset` 时用 `generic-team`。

`live-analytics` 的四个工具把一个清单里最容易糊弄的四条变成机器可判定的:

| 脚本 | 抓什么 |
|---|---|
| `partition_check.py` | 分群重叠 / 求和不等 |
| `recompute.py` | 硬编码数字 / 口径不符 |
| `trace_check.py` | 伪造 digest / 无对应查询 |
| `survivorship_check.py` | 分母排除未转化用户 |

它们以 `/tools` 挂载给三个角色(配置项 `tools`),用法见
[live-analytics/tools/README.md](templates/live-analytics/tools/README.md)。

## 访谈会问什么

PM 的提问范围是固定的,但顺序自适应:

| 维度 | 目的 |
|---|---|
| 交付物 | 最后存在的到底是什么,人怎么用它 |
| 可观察证据 | 这个领域里什么算证据(必须是能被人打开看的东西) |
| 验收形态 | 什么情况会拒收 —— 阈值、人群、时间窗、误差界 |
| 取巧模式 | 一个偷懒的实现者会怎么假装成功 |
| 失败模式 | 这类工作通常怎么搞砸 |
| 边界 | 明确不做什么、不许碰什么 |

含糊的回答会被追问一次;追问后仍不具体,记入 `open_questions`,不替用户编造。
推出来而不是被告知的内容记入 `assumptions`。

## 产物

```
my-team/
├── spec.json          访谈结论(结构化,含完整对话记录与逐条口径确认)
├── config.json        已填好 task / wall_seconds
├── phase.json         10 条阶段指令,已代入本任务
└── roles/
    ├── manager/SKILL.md
    ├── engineer/SKILL.md
    ├── researcher/SKILL.md
    └── shared/        (原样继承:constraints、delegation)
```

`spec.json` 保留在包里,既是审计记录,也是后续手动微调的依据。

## 两道防跑偏的闸

### 1. 不许重复提问

每一轮访谈都会把"已解决的问答"回传进提示词,并明确禁止重问。除此之外,
代码层面还做了一次校验:PM 抛出的问题如果和已确认的问题**文本高度相似**
(归一化后相似度 ≥ 0.82),不会被发给人类,而是回一条纠正提示,要求它
要么缩小问题范围,要么把已有答案记进 `resolutions`。

连续纠正两次仍重问,访谈以 `blocked` 结束——不会陷入无限循环,也不会让人类
反复回答同一个问题。

**刻意留的余地:**「SQL 引擎是什么」和「SQL 引擎用 DuckDB 还是 Postgres」
不算重复。后者是在前者的答案之上收窄,提示词要求 PM 这样做。

### 2. 未决问题必须在开跑前落地

PM 可能把"曝光=enter"这类没问清的东西塞进 `open_questions` 就宣布 ready。
现在这会被拦下:

```
[PM] ready
  ↓
open_questions 非空?
  ↓ 是
逐条要求人确认(输入「默认」= 接受 PM 提议的默认值)
  ↓
写入 spec.json 的 resolutions: answered / accepted_default / unresolved
  ↓
仍有 unresolved → 状态 blocked,不渲染团队包
```

`resolutions` 是显式记录,不是把问题删掉了。审查时能看到每条判断是
"人回答的"还是"接受了默认值"。

### 3. 不合规的规格会被退回,而不是崩溃

PM 宣布 `ready` 但 `spec.json` 不满足 schema(比如某个角色一条检查都没写)时,
不会直接抛异常终止,而是把具体的校验错误回传给 PM 让它修,最多两次。
两次仍不合规才以 `blocked` 结束。

这一条和"不许重复提问"是同一类设计:**把模型的失误变成可以重新收敛的反馈,
而不是让整次访谈作废。**

## 人审要看什么

生成不等于正确。审这三处:

1. **每个角色的 `domain_checks`** —— 是不是真能跑。写"数据质量要好"说明访谈没问到底。
2. **`cheating_patterns`** —— 有没有覆盖你真正担心的那种取巧。
3. **`open_questions` / `assumptions`** —— 这些是 PM 没搞定的地方,要么补进访谈,要么自己拍板。

不满意就重跑访谈,或直接改 `spec.json` 后重新渲染:

```sh
python -c "
from maworkflow.intake import load, render
render(load('my-team/spec.json'), 'my-team-v2')
"
```
