# 通用三角色协作模板

一套领域无关的「定义—实现—独立验证」协作骨架。把它复制到你的项目里,
填掉三个 `SKILL.md` 和 `phase.json` 里的占位内容,就能跑。

内核来自 EnRealWorld 的 `maworkflow.team`,已经和具体领域解耦:
**角色名、阶段、账本机制、冻结与摘要校验都不需要改,只换内容。**

---

## 1. 先说清楚这套东西在保证什么

| 机制 | 防止的失败 |
|---|---|
| 验收清单内容寻址、版本绑定 | 标准在过程中被悄悄降低 |
| 交付物冻结 + sha256 digest | 审的是一版、改的是另一版、证据来自第三版 |
| 证据必须是真实文件 | 用叙述代替结果 |
| 角色视角隔离 | 上下文全共享导致角色趋同 |
| 结构化返回契约 | 自由文本无法编排、无法审计 |
| 三态结论 | 「没跑」被当成「通过」或「失败」 |

这六条是**不变量**。换业务时不要动它们。

---

## 2. 目录

```
generic-team/
├── config.json                  ← 运行配置
├── phase.json                   ← 每个阶段给角色的指令(领域相关)
├── roles/
│   ├── manager/
│   │   ├── SKILL.md             ← 你写:如何定义验收
│   │   ├── references/protocol.md
│   │   └── scripts/checklist_tool.py
│   ├── engineer/
│   │   ├── SKILL.md             ← 你写:如何实现与自检
│   │   ├── references/tdd.md
│   │   └── scripts/
│   ├── researcher/
│   │   ├── SKILL.md             ← 你写:如何独立验证
│   │   ├── references/protocol.md
│   │   └── scripts/
│   └── shared/
│       ├── references/{constraints,delegation}.md
│       └── scripts/constraints.py
└── examples/
    ├── checklist-live-analytics.md
    └── checklist-research.md
```

---

## 3. 三步接入

### 第一步:填 `config.json`

```json
{
  "root": "../runs/my-project-01",
  "public": "../inputs/my-project",
  "task": "用一到两段话写清交付物、输入、验收、交付形式。",
  "wall_seconds": 3600,
  "runtime": "local",
  "skills": "roles",
  "phase_instructions": "phase.json",
  "domain_model": false,
  "agent": { "command": ["python", "-m", "maworkflow.team.adapters.claude"],
             "config": { "permission_mode": "acceptEdits" } }
}
```

| 字段 | 说明 |
|---|---|
| `root` | 每次运行一个新目录,运行前必须不存在 |
| `public` | 授权输入目录,必须与 `root` 不重叠 |
| `task` | 原样进入三个角色的上下文,写清交付物与验收 |
| `wall_seconds` | 整轮硬预算,到点强制终止 |
| `skills` | 指向 `roles/`;缺省用包内置的 EnRealWorld 角色 |
| `phase_instructions` | 覆盖任意 `role:phase` 指令;缺省用内置 |
| `domain_model` | `false` 关闭结构化领域记录;`"builtin"` 启用 scene graph |

路径相对于**启动 runner 时的当前目录**解析。

### 第二步:填三个 `SKILL.md`

每个角色只需要回答三个问题:

1. 我的输入在哪、产物是什么
2. 我绝对不能做什么(另一角色的权力)
3. 本领域的「可观察、可证伪」长什么样

同时在 `phase.json` 里把默认指令改成你的领域语言。默认指令里没有物理或视觉词汇,
但 `phase.json` 的措辞仍应贴合你的场景——它是每个阶段实际下发的文本。

### 第三步:跑

```sh
python -m pip install -e .
enrealworld /abs/path/to/generic-team/config.json
```

产物:

```
root/
├── result.json              # passed / incomplete / failed
├── candidates/vNNN/         # 冻结的候选(带 digest)
├── coordination/            # 账本:requirements, history, 附件快照
├── manager/output/          # 清单、复核
├── engineer/delivery/       # 实现
└── researcher/output/       # 测试计划、证据
```

---

## 4. 迁移时改什么、不改什么

**不改**

- 三个角色及其权力边界
- `scheduling.py` 的轮次与屏障
- 清单快照、候选冻结、digest 绑定
- 结构化返回契约与三态

**改**

| 位置 | 换成 |
|---|---|
| `roles/*/SKILL.md` | 你领域的角色方法论 |
| `phase.json` | 你领域的阶段指令措辞 |
| `roles/*/scripts/` | 你领域的检查工具 |
| `roles/shared/references/*.md` | 你领域的约束与委派约定 |
| `config.json` 的 `task` / `public` | 你的任务与输入 |

---

## 5. 两个场景的清单示例

- 直播用户数据分析:[examples/checklist-live-analytics.md](examples/checklist-live-analytics.md)
- 科研项目研发:[examples/checklist-research.md](examples/checklist-research.md)

它们演示同一件事:**每条验收条件都要能落到一个可执行的检查和一份可打开的证据上。**

---

## 6. 常见错误

| 现象 | 真实原因 |
|---|---|
| 清单总是被拒 | Manager 提交的文件不在 `/role/` 下,或不是 UTF-8 Markdown |
| Engineer 说「都通过了」但无证据 | 没读自检阶段指令;检查 `phase.json` 的 `engineer:self_test` |
| Researcher 复述 Engineer 结论 | `task` 里泄漏了实现细节;或 `public` 与 `root` 重叠 |
| 会议一直 `continue` | 没有可终止的判据;在 `phase.json` 里明确「无区分性测试即结束」 |
| `passed` 但 digest 对不上 | runner 会降级为 `incomplete`——这是设计,不是 bug |
