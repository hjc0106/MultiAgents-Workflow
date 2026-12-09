"""API / adapter profile storage, validation, and connection probing.

Keeps credentials local (0600 file permissions), masks secrets when sent to the
browser, and translates beginner-friendly form fields into the exact ``agent``
config dictionary expected by ``maworkflow.intake`` and ``maworkflow.team``.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_PROFILE_PATH = Path.home() / '.maworkflow' / 'ui-profile.json'

ADAPTER_MODULES = {
    'claude': 'maworkflow.team.adapters.claude',
    'codex': 'maworkflow.team.adapters.codex',
}

ADAPTER_DEFAULTS = {
    'claude': {
        'executable': 'claude',
        'model': '',
        'base_url': '',
        'api_key': '',
        'permission_mode': 'acceptEdits',
        'max_budget_usd': '',
    },
    'codex': {
        'executable': 'codex',
        'model': 'gpt-5.4',
        'reasoning_effort': 'medium',
        'base_url': '',
        'api_key': '',
    },
}


def mask_secret(value: str) -> str:
    text = (value or '').strip()
    if not text:
        return ''
    if len(text) <= 8:
        return '*' * len(text)
    return text[:4] + '...' + text[-4:]


def default_profile() -> dict[str, Any]:
    return {
        'adapter': 'claude',
        'claude': dict(ADAPTER_DEFAULTS['claude']),
        'codex': dict(ADAPTER_DEFAULTS['codex']),
    }


def load_profile(path: Path = DEFAULT_PROFILE_PATH) -> dict[str, Any]:
    profile = default_profile()
    if path.is_file():
        try:
            saved = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(saved, dict):
                if saved.get('adapter') in ADAPTER_MODULES:
                    profile['adapter'] = saved['adapter']
                for name in ADAPTER_MODULES:
                    if isinstance(saved.get(name), dict):
                        profile[name].update(saved[name])
        except (OSError, ValueError):
            pass
    return profile


def save_profile(update: dict[str, Any], path: Path = DEFAULT_PROFILE_PATH) -> dict[str, Any]:
    """Merge user form update into stored profile, preserving masked secrets."""
    current = load_profile(path)
    adapter = update.get('adapter', current['adapter'])
    if adapter not in ADAPTER_MODULES:
        raise ValueError(f'不支持的适配器类型: {adapter}')
    current['adapter'] = adapter

    for name in ADAPTER_MODULES:
        incoming = update.get(name)
        if not isinstance(incoming, dict):
            continue
        section = dict(current[name])
        for key, value in incoming.items():
            if key not in ADAPTER_DEFAULTS[name]:
                continue
            if key == 'api_key':
                text = (value or '').strip()
                # Keep existing secret if UI sends the placeholder sentinel
                if text == '__KEEP__':
                    continue
                section[key] = text
            else:
                section[key] = '' if value is None else str(value).strip()
        current[name] = section

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(current, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return current


def detect_environment(profile: dict[str, Any]) -> dict[str, Any]:
    """Inspect local CLI availability and environment variables (never leaks raw keys)."""
    claude_exe = profile.get('claude', {}).get('executable') or 'claude'
    codex_exe = profile.get('codex', {}).get('executable') or 'codex'
    return {
        'claude': {
            'cli_found': bool(shutil.which(claude_exe)),
            'cli_path': shutil.which(claude_exe) or '',
            'env_has_api_key': bool(os.environ.get('ANTHROPIC_API_KEY')),
            'env_base_url': os.environ.get('ANTHROPIC_BASE_URL', ''),
        },
        'codex': {
            'cli_found': bool(shutil.which(codex_exe)),
            'cli_path': shutil.which(codex_exe) or '',
            'env_has_api_key': bool(os.environ.get('OPENAI_API_KEY')),
            'env_base_url': os.environ.get('OPENAI_BASE_URL', ''),
        },
    }


def public_profile_view(profile: dict[str, Any]) -> dict[str, Any]:
    """Return a browser-safe copy with API keys masked."""
    view = {
        'adapter': profile['adapter'],
        'environment': detect_environment(profile),
    }
    for name in ADAPTER_MODULES:
        section = dict(profile[name])
        raw_key = section.get('api_key', '')
        section['has_api_key'] = bool(raw_key)
        section['api_key_masked'] = mask_secret(raw_key)
        section['api_key'] = ''
        view[name] = section
    return view


def build_agent_config(profile: dict[str, Any], *, unattended: bool = False) -> dict[str, Any]:
    """Convert UI profile into the ``agent`` block for intake or team runner."""
    adapter = profile.get('adapter', 'claude')
    if adapter not in ADAPTER_MODULES:
        raise ValueError(f'未知适配器: {adapter}')
    section = profile.get(adapter, {})
    env: dict[str, str] = {}
    config: dict[str, Any] = {}

    if adapter == 'claude':
        if section.get('executable'):
            config['executable'] = section['executable']
        if section.get('model'):
            config['model'] = section['model']
        perm = 'bypassPermissions' if unattended else (section.get('permission_mode') or 'acceptEdits')
        config['permission_mode'] = perm
        if section.get('max_budget_usd'):
            try:
                config['max_budget_usd'] = float(section['max_budget_usd'])
            except ValueError as exc:
                raise ValueError('单次预算 max_budget_usd 必须是数字') from exc
        if section.get('api_key'):
            env['ANTHROPIC_API_KEY'] = section['api_key']
        if section.get('base_url'):
            env['ANTHROPIC_BASE_URL'] = section['base_url']
    elif adapter == 'codex':
        if section.get('executable'):
            config['executable'] = section['executable']
        config['model'] = section.get('model') or 'gpt-5.4'
        config['reasoning_effort'] = section.get('reasoning_effort') or 'medium'
        if section.get('api_key'):
            env['OPENAI_API_KEY'] = section['api_key']
        if section.get('base_url'):
            env['OPENAI_BASE_URL'] = section['base_url']

    if env:
        config['env'] = env

    return {
        'command': [sys.executable, '-m', ADAPTER_MODULES[adapter]],
        'config': config,
    }


def test_connection(profile: dict[str, Any], *, live_probe: bool = True, timeout: int = 30) -> dict[str, Any]:
    """Verify CLI presence, version, and optionally run a minimal model ping."""
    adapter = profile.get('adapter', 'claude')
    section = profile.get(adapter, {})
    exe = section.get('executable') or adapter
    resolved = shutil.which(exe)
    steps: list[dict[str, Any]] = []

    if not resolved:
        steps.append({
            'name': '检测本地 CLI',
            'ok': False,
            'detail': f'未找到可执行命令 `{exe}`。请先安装对应 CLI 或在配置中填写完整路径。',
        })
        return {'ok': False, 'adapter': adapter, 'steps': steps, 'summary': f'未找到 {exe} 命令'}

    steps.append({'name': '检测本地 CLI', 'ok': True, 'detail': f'已找到: {resolved}'})

    # Step 2: check --version
    try:
        ver = subprocess.run([resolved, '--version'], capture_output=True, text=True, timeout=10)
        version_text = (ver.stdout or ver.stderr or '').strip().splitlines()[0] if (ver.stdout or ver.stderr) else ''
        if ver.returncode == 0:
            steps.append({'name': '版本检查', 'ok': True, 'detail': version_text or 'CLI 正常响应'})
        else:
            steps.append({'name': '版本检查', 'ok': False, 'detail': version_text or f'退出码 {ver.returncode}'})
            return {'ok': False, 'adapter': adapter, 'steps': steps, 'summary': 'CLI 版本检查失败'}
    except (OSError, subprocess.TimeoutExpired) as exc:
        steps.append({'name': '版本检查', 'ok': False, 'detail': str(exc)})
        return {'ok': False, 'adapter': adapter, 'steps': steps, 'summary': f'无法执行 {exe}: {exc}'}

    if not live_probe:
        return {'ok': True, 'adapter': adapter, 'steps': steps, 'summary': 'CLI 本地检查通过'}

    # Step 3: lightweight live model probe
    agent = build_agent_config(profile)
    env = dict(os.environ, **(agent['config'].get('env') or {}))
    started = time.monotonic()

    if adapter == 'claude':
        cmd = [resolved, '-p', 'Reply with exactly: OK', '--output-format', 'text']
        if section.get('model'):
            cmd += ['--model', section['model']]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
            elapsed = round(time.monotonic() - started, 2)
            out = (proc.stdout or '').strip()
            err = (proc.stderr or '').strip()
            if proc.returncode == 0 and out:
                steps.append({
                    'name': '模型连通性测试',
                    'ok': True,
                    'detail': f'连通成功（耗时 {elapsed}s），返回: {out[:120]}',
                })
                return {'ok': True, 'adapter': adapter, 'steps': steps, 'summary': f'连接成功（{elapsed}s）'}
            detail = (err or out or f'退出码 {proc.returncode}')[:300]
            steps.append({'name': '模型连通性测试', 'ok': False, 'detail': detail})
            return {'ok': False, 'adapter': adapter, 'steps': steps, 'summary': '模型调用失败，请检查 API Key / Base URL / 登录状态'}
        except subprocess.TimeoutExpired:
            steps.append({'name': '模型连通性测试', 'ok': False, 'detail': f'超过 {timeout}s 未响应，请检查网络或代理设置'})
            return {'ok': False, 'adapter': adapter, 'steps': steps, 'summary': '模型请求超时'}
        except OSError as exc:
            steps.append({'name': '模型连通性测试', 'ok': False, 'detail': str(exc)})
            return {'ok': False, 'adapter': adapter, 'steps': steps, 'summary': str(exc)}

    if adapter == 'codex':
        cmd = [resolved, 'exec', '--skip-git-repo-check', '--model', section.get('model') or 'gpt-5.4', 'Reply with exactly: OK']
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
            elapsed = round(time.monotonic() - started, 2)
            out = (proc.stdout or '').strip()
            err = (proc.stderr or '').strip()
            if proc.returncode == 0:
                steps.append({
                    'name': '模型连通性测试',
                    'ok': True,
                    'detail': f'连通成功（耗时 {elapsed}s）',
                })
                return {'ok': True, 'adapter': adapter, 'steps': steps, 'summary': f'连接成功（{elapsed}s）'}
            detail = (err or out or f'退出码 {proc.returncode}')[:300]
            steps.append({'name': '模型连通性测试', 'ok': False, 'detail': detail})
            return {'ok': False, 'adapter': adapter, 'steps': steps, 'summary': 'Codex 调用失败，请检查 API Key 或登录状态'}
        except subprocess.TimeoutExpired:
            steps.append({'name': '模型连通性测试', 'ok': False, 'detail': f'超过 {timeout}s 未响应'})
            return {'ok': False, 'adapter': adapter, 'steps': steps, 'summary': '模型请求超时'}
        except OSError as exc:
            steps.append({'name': '模型连通性测试', 'ok': False, 'detail': str(exc)})
            return {'ok': False, 'adapter': adapter, 'steps': steps, 'summary': str(exc)}

    return {'ok': False, 'adapter': adapter, 'steps': steps, 'summary': '未知适配器'}
