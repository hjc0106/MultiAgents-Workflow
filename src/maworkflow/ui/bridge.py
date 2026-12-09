"""Stateful bridges connecting the Web Workbench to intake, skill review, and runner."""
from __future__ import annotations

import json
import queue
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from maworkflow.intake import invariants, package as pkg, presets
from maworkflow.intake.session import Interview
from maworkflow.intake.spec import ROLE_NAMES, Spec
from maworkflow.team.runner import run as run_team


def _read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def _spec_progress(spec_data: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Compute the 6-dimension interview progress indicators from partial spec.json."""
    data = spec_data or {}
    dims = [
        ('deliverable', '交付物', bool((data.get('deliverable') or '').strip())),
        ('observable_evidence', '可观察证据', bool(data.get('observable_evidence'))),
        ('acceptance_shape', '验收标准', bool(data.get('acceptance_shape'))),
        ('cheating_patterns', '防作弊红线', bool(data.get('cheating_patterns'))),
        ('failure_modes', '典型失败模式', bool(data.get('failure_modes'))),
        ('roles', '三角色检查项', all(
            bool((data.get('roles') or {}).get(r, {}).get('domain_checks'))
            for r in ROLE_NAMES
        )),
    ]
    return [{'key': k, 'label': label, 'done': done} for k, label, done in dims]


class WebInterview(Interview):
    """Non-blocking Interview subclass bridged to a browser via queues."""

    def __init__(self, config: dict[str, Any], destination: Path, *,
                 preset: str = 'generic-team', initial_goal: str = ''):
        super().__init__(config, destination, preset=preset)
        self.initial_goal = (initial_goal or '').strip()
        self._first_call = True
        self._lock = threading.Lock()
        self._answer_queue: queue.Queue[list[str] | None] = queue.Queue()
        self._stop_requested = False

        self.id = uuid.uuid4().hex[:10]
        self.state = 'idle'  # idle | thinking | waiting_answers | waiting_open | ready | blocked | aborted | error
        self.pending_questions: list[str] = []
        self.messages: list[dict[str, Any]] = []
        self.outcome: dict[str, Any] | None = None
        self.error: str = ''
        self.progress: list[dict[str, Any]] = _spec_progress(None)
        self.turn_count = 0

        if self.initial_goal:
            self._append_message('user', self.initial_goal, kind='goal')

    def _append_message(self, role: str, text: str, *, kind: str = 'text',
                        questions: list[str] | None = None, turn: int | None = None):
        with self._lock:
            self.messages.append({
                'role': role,
                'text': text,
                'kind': kind,
                'questions': questions or [],
                'turn': turn,
                'ts': time.time(),
            })

    def _refresh_progress(self):
        spec_data = _read_json(self.root / 'role' / 'spec.json')
        with self._lock:
            self.progress = _spec_progress(spec_data)

    def _call(self, prompt: str):
        if self._first_call and self.initial_goal:
            self._first_call = False
            prompt = (
                prompt
                + '\n\n## Human initial description\n\n'
                + self.initial_goal
                + '\n\nUse this as the starting context alongside any files in /public. '
                  'Do not re-ask what is already clear here.\n'
            )
        else:
            self._first_call = False

        with self._lock:
            self.state = 'thinking'
            self.turn_count += 1
            current_turn = self.turn_count

        result = super()._call(prompt)
        self._refresh_progress()
        self._append_message(
            'pm',
            result.summary,
            kind=result.decision,
            questions=list(result.questions or []),
            turn=current_turn,
        )
        return result

    def _wait_for_browser(self, questions: list[str], wait_state: str) -> list[str]:
        with self._lock:
            self.state = wait_state
            self.pending_questions = list(questions)
        answers = self._answer_queue.get()
        with self._lock:
            self.pending_questions = []
            if answers is None or self._stop_requested:
                return []
            self.state = 'thinking'
        return answers

    def ask_human(self, questions: list[str]) -> list[str]:
        answers = self._wait_for_browser(questions, 'waiting_answers')
        if answers:
            summary = '\n'.join(f'{i}. {a}' for i, a in enumerate(answers, 1))
            self._append_message('user', summary, kind='answers')
        return answers

    def ask_open_questions(self, questions: list[str]) -> list[str]:
        self._append_message(
            'pm',
            '以下未决问题在开跑前必须逐条确认（可以直接点「接受默认值」，也可以填写你的具体口径）：',
            kind='open_questions',
            questions=list(questions),
        )
        answers = self._wait_for_browser(questions, 'waiting_open')
        if answers:
            summary = '\n'.join(f'{i}. {a}' for i, a in enumerate(answers, 1))
            self._append_message('user', summary, kind='open_answers')
        return answers

    def submit_answers(self, answers: list[str]):
        cleaned = [(a or '').strip() for a in answers]
        self._answer_queue.put(cleaned)

    def stop(self):
        with self._lock:
            self._stop_requested = True
        self._answer_queue.put(None)

    def start_async(self):
        thread = threading.Thread(target=self._run_worker, daemon=True)
        thread.start()
        return thread

    def _run_worker(self):
        try:
            outcome = self.run()
            # Wire user's actual public path and agent config into rendered package config.json
            if outcome.get('status') == 'ready' and outcome.get('package'):
                pkg_dir = Path(outcome['package'])
                cfg_path = pkg_dir / 'config.json'
                if cfg_path.is_file():
                    cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
                    cfg['public'] = str(self.public)
                    cfg['agent'] = self.config['agent']
                    cfg['root'] = str((pkg_dir.parent / (pkg_dir.name + '-run')).resolve())
                    cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
            with self._lock:
                self.outcome = outcome
                self.state = outcome.get('status', 'blocked')
                self.pending_questions = []
            self._refresh_progress()
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self.error = str(exc)
                self.state = 'error'
                self.pending_questions = []
            self._append_message('system', f'访谈执行出错: {exc}', kind='error')

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                'id': self.id,
                'state': self.state,
                'preset': self.preset,
                'public': str(self.public),
                'destination': str(self.destination),
                'turn': self.turn_count,
                'max_turns': self.max_turns,
                'pending_questions': list(self.pending_questions),
                'messages': list(self.messages),
                'progress': list(self.progress),
                'outcome': self.outcome,
                'error': self.error,
            }


# --- Skill & Package Review Service ------------------------------------------

def list_packages(search_root: Path) -> list[dict[str, Any]]:
    """Find generated team packages (directories containing spec.json and roles/)."""
    results: list[dict[str, Any]] = []
    if not search_root.is_dir():
        return results
    for spec_path in sorted(search_root.rglob('spec.json'), key=lambda p: p.stat().st_mtime, reverse=True):
        pkg_dir = spec_path.parent
        if not (pkg_dir / 'roles').is_dir():
            continue
        spec_data = _read_json(spec_path) or {}
        results.append({
            'name': pkg_dir.name,
            'path': str(pkg_dir.resolve()),
            'task': (spec_data.get('task') or '')[:120],
            'has_tools': (pkg_dir / 'tools').is_dir(),
            'invariant_problems': pkg.check_invariants(pkg_dir),
            'mtime': spec_path.stat().st_mtime,
        })
    return results


def load_package_review(package_dir: Path) -> dict[str, Any]:
    """Load a team package for visual review: editable spec + locked invariants."""
    package_dir = Path(package_dir).resolve()
    spec_path = package_dir / 'spec.json'
    if not spec_path.is_file():
        raise FileNotFoundError(f'目录中未找到 spec.json: {package_dir}')

    spec_data = json.loads(spec_path.read_text(encoding='utf-8'))
    config_data = _read_json(package_dir / 'config.json') or {}
    problems = pkg.check_invariants(package_dir)

    roles_detail: dict[str, Any] = {}
    for role in ROLE_NAMES:
        skill_path = package_dir / 'roles' / role / 'SKILL.md'
        raw = skill_path.read_text(encoding='utf-8') if skill_path.is_file() else ''
        idx = raw.find(invariants.HEADING)
        if idx >= 0:
            editable_md = raw[:idx].strip()
            invariant_md = raw[idx:].strip()
        else:
            editable_md = raw.strip()
            invariant_md = ''
        roles_detail[role] = {
            'skill_path': str(skill_path),
            'editable_md': editable_md,
            'invariant_md': invariant_md,
            'full_md': raw,
        }

    tools_list: list[dict[str, str]] = []
    tools_dir = package_dir / 'tools'
    if tools_dir.is_dir():
        for py in sorted(tools_dir.glob('*.py')):
            if py.name in ('__init__.py', 'common.py'):
                continue
            first_doc = ''
            for line in py.read_text(encoding='utf-8').splitlines()[:6]:
                stripped = line.strip().strip('"').strip("'")
                if stripped and not stripped.startswith('#'):
                    first_doc = stripped
                    break
            tools_list.append({'name': py.name, 'summary': first_doc})

    preset_name = 'live-analytics' if (package_dir / 'tools').is_dir() else 'generic-team'
    return {
        'path': str(package_dir),
        'name': package_dir.name,
        'preset': preset_name,
        'spec': spec_data,
        'config': config_data,
        'roles_detail': roles_detail,
        'tools': tools_list,
        'invariant_problems': problems,
        'invariants_ok': len(problems) == 0,
    }


def save_and_rerender_package(package_dir: Path, spec_data: dict[str, Any], *,
                              config_overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate edited spec, re-render SKILL.md with locked invariants, preserve config."""
    package_dir = Path(package_dir).resolve()
    spec = Spec.model_validate(spec_data)
    old_config = _read_json(package_dir / 'config.json') or {}
    has_tools = (package_dir / 'tools').is_dir()
    preset_name = 'live-analytics' if has_tools else 'generic-team'

    temp_dest = package_dir.with_name(package_dir.name + '.rerender-' + uuid.uuid4().hex[:6])
    backup_dir = package_dir.with_name(package_dir.name + '.bak-' + uuid.uuid4().hex[:6])
    try:
        presets.render(spec, temp_dest, preset=preset_name)
        # Preserve existing runtime config (agent, public, root) + apply overrides
        new_cfg_path = temp_dest / 'config.json'
        new_cfg = json.loads(new_cfg_path.read_text(encoding='utf-8'))
        for key in ('root', 'public', 'agent', 'runtime'):
            if key in old_config:
                new_cfg[key] = old_config[key]
        new_cfg['task'] = spec.task
        new_cfg['wall_seconds'] = spec.wall_seconds
        if config_overrides:
            for key in ('root', 'public', 'wall_seconds', 'agent'):
                if key in config_overrides and config_overrides[key] is not None:
                    new_cfg[key] = config_overrides[key]
        new_cfg_path.write_text(json.dumps(new_cfg, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

        if package_dir.exists():
            package_dir.rename(backup_dir)
        temp_dest.rename(package_dir)
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
    except Exception:
        if temp_dest.exists():
            shutil.rmtree(temp_dest)
        if backup_dir.exists() and not package_dir.exists():
            backup_dir.rename(package_dir)
        raise

    return load_package_review(package_dir)


# --- Team Run Tracker --------------------------------------------------------

class TeamRunTracker:
    """Runs ``maworkflow.team.runner.run`` in background and serves live status."""

    def __init__(self, package_dir: Path, config: dict[str, Any]):
        self.id = uuid.uuid4().hex[:10]
        self.package_dir = Path(package_dir).resolve()
        self.config = dict(config)
        self.root = Path(self.config['root']).resolve()
        self._lock = threading.Lock()
        self.state = 'starting'  # starting | running | passed | failed | error
        self.started_at = time.time()
        self.finished_at: float | None = None
        self.result: dict[str, Any] | None = None
        self.error = ''

    def start_async(self):
        thread = threading.Thread(target=self._worker, daemon=True)
        thread.start()
        return thread

    def _worker(self):
        with self._lock:
            self.state = 'running'
        try:
            # Resolve relative paths against package_dir just like config files expect
            cfg = dict(self.config)
            for key in ('skills', 'phase_instructions', 'tools'):
                val = cfg.get(key)
                if isinstance(val, str) and val and not Path(val).is_absolute():
                    candidate = (self.package_dir / val).resolve()
                    if candidate.exists():
                        cfg[key] = str(candidate)
            outcome = run_team(cfg)
            with self._lock:
                self.result = outcome
                self.state = outcome.get('status', 'failed')
                self.finished_at = time.time()
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self.error = str(exc)
                self.state = 'error'
                self.finished_at = time.time()

    def _list_deliverables(self) -> list[dict[str, Any]]:
        files: list[dict[str, Any]] = []
        cand_dir = self.root / 'candidates'
        target = None
        if cand_dir.is_dir():
            versions = sorted([p for p in cand_dir.iterdir() if p.is_dir()])
            if versions:
                target = versions[-1]
        if target is None:
            delivery = self.root / 'engineer' / 'delivery'
            if delivery.is_dir():
                target = delivery
        if target and target.is_dir():
            for item in sorted(target.rglob('*')):
                if item.is_file():
                    rel = str(item.relative_to(self.root))
                    files.append({
                        'name': str(item.relative_to(target)),
                        'rel_path': rel,
                        'size': item.stat().st_size,
                    })
        return files[:100]

    def snapshot(self) -> dict[str, Any]:
        coord = self.root / 'coordination'
        state_json = _read_json(coord / 'state.json') or {}
        history = _read_json(coord / 'history.json') or []
        receipt = _read_json(coord / 'requirement-receipt.json') or {}
        checklist_path = coord / 'requirement-checklist.md'
        checklist = checklist_path.read_text(encoding='utf-8') if checklist_path.is_file() else ''

        with self._lock:
            elapsed = round((self.finished_at or time.time()) - self.started_at, 1)
            return {
                'id': self.id,
                'state': self.state,
                'package_dir': str(self.package_dir),
                'root': str(self.root),
                'elapsed_seconds': elapsed,
                'wall_seconds': self.config.get('wall_seconds', 3600),
                'stage': state_json.get('stage', 'initializing'),
                'round': state_json.get('round', 0),
                'candidate_digest': state_json.get('candidate_digest'),
                'latest': state_json.get('latest', {}),
                'tasks': state_json.get('tasks', {}),
                'receipt': receipt,
                'checklist': checklist,
                'history': history[-40:],
                'deliverables': self._list_deliverables(),
                'result': self.result,
                'error': self.error,
            }

    def read_file(self, rel_path: str) -> str:
        target = (self.root / rel_path).resolve()
        if not str(target).startswith(str(self.root)):
            raise ValueError('不允许访问运行目录之外的文件')
        if not target.is_file():
            raise FileNotFoundError(f'文件不存在: {rel_path}')
        return target.read_text(encoding='utf-8', errors='replace')[:100000]
