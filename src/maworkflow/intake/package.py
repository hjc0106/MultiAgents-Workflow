"""Render a team package from an interviewed domain brief.

Role skills are generated; invariants are appended verbatim from the exemplar
template so the PM cannot weaken them. Shared reference documents are copied.
"""
import json
import shutil
from pathlib import Path

from . import invariants
from .spec import Spec

ROLE_TITLES = dict(manager='Manager', engineer='Engineer', researcher='Researcher')
ROLE_ONELINE = dict(
    manager='定义并守护验收标准;不实现、不替 Engineer 验收。',
    engineer='实现与自检。不定义成功标准,不自己验收。',
    researcher='独立验证与证据分析。不能修工件,只能证明它错在哪。',
)
ROLE_TABLES = dict(
    manager='| `/role/checklist.md` | 验收清单 | 提交即冻结为内容寻址快照 |\n| `/role/*.md` | 复核记录、会议纪要 | 普通文件 |',
    engineer='| `/workspace/output/**` | 可运行交付物 | 冻结为 candidates/vNNN |\n| `/role/*.json` | 自检记录 | 普通文件 |',
    researcher='| `/role/test-plan.md` | 独立测试计划 | 普通文件 |\n| `/role/evidence/**` | 绑定 digest 的证据 | 普通文件 |',
)
ROLE_INPUTS = dict(
    manager='- 原始任务与本轮协议:`/role-context.txt`\n- 授权输入:`/public`\n- 协作账本:`/coordination/`',
    engineer='- 原始任务:`/role-context.txt`\n- 授权输入:`/public`\n- 可选的既有项目:`/input-seed`\n- 已接受的验收清单:`/coordination/requirement-checklist.md`(生成阶段可能还没有,不要等)',
    researcher='- 原始任务:`/role-context.txt`\n- 授权输入:`/public`\n- 冻结候选:`/candidate`(只读)与其绑定 `/candidate-binding.json`\n- 协作账本:`/coordination/`',
)


def _bullets(items, empty='(未提供)'):
    items = [item.strip() for item in items if item and item.strip()]
    return '\n'.join('- '+item for item in items) if items else empty


def _numbered(items):
    return '\n'.join(f'{i}. {item}' for i, item in enumerate(items, 1))


def render_skill(spec, role, invariant_text):
    role_spec = spec.roles[role]
    checks = _numbered(role_spec.domain_checks)
    parts = [
        f'---\nname: {role}\ndescription: {ROLE_ONELINE[role]}\n---\n',
        f'# {ROLE_TITLES[role]}\n',
        f'## 你在这个任务中的位置\n\n**你负责:** {role_spec.owns}\n\n'
        f'**你不能:** {role_spec.cannot}\n',
        f'## 输入\n\n{ROLE_INPUTS[role]}\n',
        f'## 产物\n\n| 路径 | 内容 | 生命周期 |\n|---|---|---|\n{ROLE_TABLES[role]}\n',
        f'## 本任务的验收形态\n\n{_bullets(spec.acceptance_shape)}\n',
        f'## 什么算证据\n\n{_bullets(spec.observable_evidence)}\n',
        f'## 不允许的取巧\n\n{_bullets(spec.cheating_patterns)}\n',
    ]
    if spec.failure_modes:
        parts.append(f'## 本领域的典型失败模式\n\n{_bullets(spec.failure_modes)}\n')
    parts.append(f'## 你在这个任务中要跑的检查\n\n{checks}\n')
    if spec.assumptions:
        parts.append(f'## 已声明的假设\n\n{_bullets(spec.assumptions)}\n')
    if spec.open_questions:
        parts.append(f'## 未决问题\n\n{_bullets(spec.open_questions)}\n')
    parts.append(invariant_text+'\n')
    return '\n'.join(parts)


def render_phase(spec):
    """Per-domain phase instructions; the boilerplate is domain-neutral."""
    task_line = spec.task.strip().replace('\n', ' ')
    return {
        'manager:intake': (
            '读本角色的 SKILL.md 与原始输入。\n'
            f'任务: {task_line}\n'
            '把每一条要求映射成一条可执行、可观察、可证伪的验收条目;标注来源引用、检查方法和证据类型。\n'
            '提交前对照原始输入自查:有没有漏掉的、被弱化的、被替换的交付物、数值、禁令和验收条件。\n'
            '用 checklist_tool.py 提交清单。Engineer 与 Researcher 在此期间并行工作。'),
        'manager:work': (
            '维护需求与分工。\n'
            '检查 /coordination/requirement-receipt.json;若被拒绝,修正后重新提交。\n'
            '执行结论可以保持未验证,未决问题不必全部关闭。'),
        'manager:manager_review': (
            '拿冻结的候选、Engineer 的修复记录和 Researcher 的发现,逐条对照已接受的清单。\n'
            '核对候选版本、清单版本和证据版本是否一致;如果 Engineer 没有报告当前清单版本,视其自检覆盖为未确认。\n'
            '列出未检查或未报告的条目;不要从沉默推断通过。\n'
            '把实际输入值与原始来源逐项比对。任何替换都要核对 baseline 结果、失败或不兼容的证据,以及替换理由。\n'
            '把"输入一致性"和"实际效果"分开记录,并标出未验证的检查。\n'
            '实质性问题必须用有实验支持改动和独立复测来关闭,不能靠汇报关闭。'),
        'manager:meeting': (
            '主持决策:返回 decision=engineer/researcher 并在 messages 中向对应角色提问,'
            '或 decision=continue 并给出可选 dispatch [{role,instruction}],'
            '或 decision=finish 并给出 status 和被审的 candidate_digest。\n'
            '不得认证未验证的条件。\n'
            '只要预算内还存在可行的、能区分不同解释的测试,就继续。\n'
            '否则记录已尝试的测试、阻塞点和未满足的条件。'),
        'engineer:work': (
            '从原始输入在 /workspace/output 实现。\n'
            '不要等清单再开工。\n'
            '提供执行入口、可复现的环境说明和证据。'),
        'engineer:self_test': (
            '生成阶段已结束。\n'
            '读 /coordination/requirement-checklist.md 及其版本(见 /coordination/requirement-handoff.json),'
            '对照实现逐条检查,能修的就修。\n'
            '报告实际使用的输入和数值;替换项附 baseline 检查结果、失败或不兼容证据与理由。\n'
            '在返回 JSON 的 requirement_version 字段里写明你依据的清单版本,并报告已检查项、未检查项、发现和证据。\n'
            '不要声称没跑过的检查。'),
        'engineer:repair': (
            '针对 Researcher 对 /candidate 的发现和证据做一次修复。\n'
            '跑能区分不同解释的测试,依据观察更新可变工件,并重跑受影响的检查。\n'
            '受阻或无法定论的发现保持未解决,并附证据。\n'
            '使用 /coordination/requirement-checklist.md 做自检;版本见 /coordination/requirement-handoff.json,'
            '并在 requirement_version 中返回。\n'
            '不要声称没跑过的检查。'),
        'researcher:work': (
            '从原始输入独立推导测试,不要复述 Engineer 的思路。\n'
            '覆盖初始条件、过程、最终结果,以及边界与失败路径。'),
        'researcher:review': (
            '对冻结的 /candidate 做独立测试,对照原始输入。\n'
            '把输入一致性和观察到的效果分开记录,证据绑定 candidate_digest。\n'
            '把需求冲突报告给 Manager。\n'
            '遇到实质歧义或差异,写出互相竞争的解释并设计一个能区分它们的测试,用原始输入或独立观察执行。\n'
            '尽可能执行,并把证据和给 Engineer 的修改建议通过 messages/attachments 发给 Manager。\n'
            '未解决的实质发现保持 failed,并附已尝试的测试和阻塞点。'),
        'researcher:retest': (
            '针对新 /candidate 复测受影响的发现,证据绑定新的 candidate_digest。\n'
            '重跑区分性测试,以及原先失败的检查对 baseline 的对照。\n'
            '只汇报不修复,不足以关闭一个实现层面的差异。'),
    }


def _public_dir(inputs):
    """The runner copies a whole directory; a bare file input needs its parent."""
    for item in inputs:
        if item.startswith('/public/'):
            parent = item[len('/public/'):].partition('/')[0]
            return '/public' if parent else '/public'
    if inputs:
        first = inputs[0]
        if first.startswith('/'):
            return str(Path(first).parent)
    return 'REPLACE'


def render(spec, destination, template=None):
    """Write a complete, runnable team package to ``destination``."""
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError('destination already exists: '+str(destination))
    source = Path(template or invariants.TEMPLATE)
    blocks = invariants.all_blocks()

    staging = destination.with_name(destination.name+'.staging')
    if staging.exists():
        shutil.rmtree(staging)
    roles = staging/'roles'
    for role in ('manager', 'engineer', 'researcher', 'shared'):
        shutil.copytree(source/'roles'/role, roles/role)
    for role in ('manager', 'engineer', 'researcher'):
        skills = roles/role/'SKILL.md'
        skills.chmod(0o644)
        skills.write_text(render_skill(spec, role, blocks[role]), encoding='utf-8')

    (staging/'phase.json').write_text(json.dumps(render_phase(spec), indent=2, ensure_ascii=False)+'\n',
                                      encoding='utf-8')
    public = _public_dir(spec.inputs)
    config = dict(root='../runs/REPLACE-01', public=public, task=spec.task,
                  wall_seconds=spec.wall_seconds, runtime='local',
                  skills='roles', phase_instructions='phase.json', domain_model=False,
                  agent=dict(command=['python', '-m', 'maworkflow.team.adapters.claude'],
                             config=dict(permission_mode='acceptEdits')))
    (staging/'config.json').write_text(json.dumps(config, indent=2, ensure_ascii=False)+'\n', encoding='utf-8')
    (staging/'spec.json').write_text(spec.model_dump_json(indent=2)+'\n', encoding='utf-8')
    staging.rename(destination)
    return destination


def check_invariants(package):
    """Return problems where a generated package weakened its invariants."""
    package = Path(package)
    problems = []
    expected = invariants.all_blocks()
    for role, text in expected.items():
        path = package/'roles'/role/'SKILL.md'
        if not path.is_file():
            problems.append(f'{role}: SKILL.md missing')
            continue
        body = path.read_text(encoding='utf-8')
        if invariants.HEADING not in body:
            problems.append(f'{role}: invariant section missing')
            continue
        section = body[body.find(invariants.HEADING):].strip()
        if section != text.strip():
            problems.append(f'{role}: invariant section differs from the exemplar')
    return problems
