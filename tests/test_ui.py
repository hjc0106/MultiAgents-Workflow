"""Tests for the EnRealWorld local Web Workbench (profiles, review, HTTP API, interview bridge).

Runs under pytest or directly with ``python tests/test_ui.py``.
"""
from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from maworkflow.intake import invariants, presets
from maworkflow.intake.spec import Spec
from maworkflow.ui.bridge import (
    WebInterview,
    load_package_review,
    save_and_rerender_package,
)
from maworkflow.ui.profiles import (
    build_agent_config,
    load_profile,
    public_profile_view,
    save_profile,
    test_connection as probe_connection,
)
from maworkflow.ui.server import create_server

SAMPLE_SPEC = {
    'task': '分析直播间用户转化行为，交付带 SQL 的报告与可重跑脚本。',
    'deliverable': 'report.md + metrics.json + run.py',
    'inputs': ['/public/events_sample.csv'],
    'observable_evidence': ['每个数字绑定可执行 SQL 与输入 sha256'],
    'acceptance_shape': ['分群互斥且求和等于总量', '转化窗口为曝光后 24h'],
    'cheating_patterns': ['硬编码期望值', '分母排除未转化用户'],
    'failure_modes': ['幸存者偏差'],
    'roles': {
        'manager': {
            'owns': '定义验收清单并终审证据',
            'cannot': '自己写分析脚本',
            'domain_checks': ['核对每个数字是否绑定 SQL 与快照 sha256'],
        },
        'engineer': {
            'owns': '实现可重跑分析脚本与报告',
            'cannot': '自行宣布验收通过',
            'domain_checks': ['清缓存重跑并核对输出 digest 一致'],
        },
        'researcher': {
            'owns': '独立攻击并验证冻结候选',
            'cannot': '修改冻结候选代码',
            'domain_checks': ['运行 /tools/survivorship_check.py 检测幸存者偏差'],
        },
    },
    'assumptions': ['时区默认 UTC'],
    'wall_seconds': 1800,
}


def test_profile_save_mask_and_build():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'profile.json'
        saved = save_profile({
            'adapter': 'claude',
            'claude': {
                'api_key': 'sk-ant-1234567890abcd',
                'base_url': 'https://proxy.example.com',
                'model': 'claude-sonnet-4-5',
                'max_budget_usd': '10',
            },
        }, path)
        view = public_profile_view(saved)
        assert view['claude']['api_key'] == ''
        assert view['claude']['has_api_key'] is True
        assert view['claude']['api_key_masked'] == 'sk-a...abcd'

        # Saving with __KEEP__ preserves the secret
        saved2 = save_profile({
            'adapter': 'claude',
            'claude': {'api_key': '__KEEP__', 'model': 'claude-opus-4'},
        }, path)
        assert saved2['claude']['api_key'] == 'sk-ant-1234567890abcd'
        assert load_profile(path)['claude']['model'] == 'claude-opus-4'

        agent = build_agent_config(saved2, unattended=True)
        assert agent['config']['permission_mode'] == 'bypassPermissions'
        assert agent['config']['env']['ANTHROPIC_API_KEY'] == 'sk-ant-1234567890abcd'
        assert agent['config']['env']['ANTHROPIC_BASE_URL'] == 'https://proxy.example.com'
        assert agent['config']['max_budget_usd'] == 10.0


def test_connection_probe_missing_cli():
    profile = {
        'adapter': 'claude',
        'claude': {'executable': 'definitely-not-a-real-cli-xyz-999'},
        'codex': {},
    }
    res = probe_connection(profile, live_probe=False)
    assert res['ok'] is False
    assert '未找到' in res['summary']


def test_package_review_and_rerender_preserves_invariants_and_tools():
    with tempfile.TemporaryDirectory() as tmp:
        pkg_dir = Path(tmp) / 'live-pkg'
        presets.render(Spec.model_validate(SAMPLE_SPEC), pkg_dir, preset='live-analytics')

        review = load_package_review(pkg_dir)
        assert review['invariants_ok'] is True
        assert review['preset'] == 'live-analytics'
        assert any(t['name'] == 'survivorship_check.py' for t in review['tools'])
        assert invariants.HEADING in review['roles_detail']['manager']['invariant_md']

        # Edit spec and re-render
        edited = dict(review['spec'])
        edited['roles']['researcher']['domain_checks'].append('运行 /tools/partition_check.py 检查分群互斥')
        updated = save_and_rerender_package(pkg_dir, edited)
        assert updated['invariants_ok'] is True
        assert (pkg_dir / 'tools' / 'survivorship_check.py').is_file()
        assert 'partition_check.py' in updated['roles_detail']['researcher']['full_md']

        # Tampering with invariant is detected
        mgr_skill = pkg_dir / 'roles' / 'manager' / 'SKILL.md'
        mgr_skill.write_text('# weakened\n', encoding='utf-8')
        broken = load_package_review(pkg_dir)
        assert broken['invariants_ok'] is False
        assert broken['invariant_problems']


def test_http_server_endpoints():
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp) / 'ws'
        ws.mkdir()
        profile_path = Path(tmp) / 'ui-profile.json'
        server, state = create_server('127.0.0.1', 0, workspace=ws, profile_path=profile_path)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{port}'

        def get_json(url):
            with urllib.request.urlopen(base + url) as resp:
                return json.loads(resp.read().decode('utf-8'))

        def post_json(url, payload):
            req = urllib.request.Request(
                base + url,
                data=json.dumps(payload).encode('utf-8'),
                headers={'Content-Type': 'application/json'},
                method='POST',
            )
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read().decode('utf-8'))

        try:
            # 1. HTML index
            with urllib.request.urlopen(base + '/') as resp:
                html = resp.read().decode('utf-8')
            assert 'MultiAgents-Workflow' in html

            # 2. Info & presets
            info = get_json('/api/info')
            assert any(p['id'] == 'live-analytics' for p in info['presets'])

            # 3. Profile round-trip
            prof = post_json('/api/profile', {
                'adapter': 'claude',
                'claude': {'api_key': 'sk-test-secret-9876', 'model': 'claude-sonnet-4-5'},
            })
            assert prof['claude']['has_api_key'] is True
            assert prof['claude']['api_key'] == ''

            # 4. Upload input CSV & list
            csv_b64 = base64.b64encode(b'user_id,event,ts\n1,enter,2026-01-01T00:00:00Z\n').decode('ascii')
            up = post_json('/api/inputs/upload', {'filename': 'events.csv', 'content_base64': csv_b64})
            assert up['ok'] is True
            listed = get_json('/api/inputs/list')
            assert any(f['name'] == 'events.csv' for f in listed['files'])

            # 5. Package list + load + save via HTTP
            pkg_dir = state.packages_dir / 'demo-live'
            presets.render(Spec.model_validate(SAMPLE_SPEC), pkg_dir, preset='live-analytics')
            pkgs = get_json('/api/packages')['packages']
            assert any(p['name'] == 'demo-live' for p in pkgs)
            loaded = post_json('/api/package/load', {'path': str(pkg_dir)})
            assert loaded['invariants_ok'] is True
            loaded['spec']['assumptions'].append('机器人名单按日快照固定')
            saved_pkg = post_json('/api/package/save', {'path': str(pkg_dir), 'spec': loaded['spec']})
            assert saved_pkg['invariants_ok'] is True
            assert '机器人名单按日快照固定' in saved_pkg['spec']['assumptions']
        finally:
            server.shutdown()
            server.server_close()


def test_web_interview_bridge_end_to_end():
    """Verify WebInterview turns, answer submission, open-question confirmation, and rendering."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        fake_pm = tmp_path / 'fake_pm.py'
        fake_pm.write_text(
            'import json, sys\n'
            'from pathlib import Path\n'
            'req = json.loads(sys.stdin.read())\n'
            'role = Path(req["paths"]["/role"])\n'
            'role.mkdir(parents=True, exist_ok=True)\n'
            'state_file = role / "turn.txt"\n'
            'turn = int(state_file.read_text()) + 1 if state_file.exists() else 1\n'
            'state_file.write_text(str(turn))\n'
            'spec = ' + json.dumps(SAMPLE_SPEC, ensure_ascii=False) + '\n'
            'if turn == 1:\n'
            '    (role / "result.json").write_text(json.dumps({\n'
            '        "status": "passed", "summary": "请确认转化窗口",\n'
            '        "decision": "ask", "questions": ["转化窗口是否固定为 24 小时？"]\n'
            '    }, ensure_ascii=False))\n'
            'else:\n'
            '    spec["open_questions"] = ["曝光事件是否等同于 enter？"]\n'
            '    spec_path = role / "spec.json"\n'
            '    spec_path.write_text(json.dumps(spec, ensure_ascii=False))\n'
            '    (role / "result.json").write_text(json.dumps({\n'
            '        "status": "passed", "summary": "规格已整理完成",\n'
            '        "decision": "ready", "spec_path": str(spec_path)\n'
            '    }, ensure_ascii=False))\n'
            'print(json.dumps({"session": "s1", "result": {"status": "passed"}}))\n',
            encoding='utf-8',
        )
        public_dir = tmp_path / 'public'
        public_dir.mkdir()
        dest = tmp_path / 'out-pkg'
        iv = WebInterview(
            {
                'root': str(tmp_path / 'iv-run'),
                'public': str(public_dir),
                'max_turns': 6,
                'agent': {'command': [sys.executable, str(fake_pm)], 'config': {}},
            },
            dest,
            preset='live-analytics',
            initial_goal='我要做直播间转化分析',
        )
        iv.start_async()

        # Wait for turn 1 question
        deadline = time.time() + 10
        while time.time() < deadline and iv.snapshot()['state'] != 'waiting_answers':
            time.sleep(0.05)
        snap = iv.snapshot()
        assert snap['state'] == 'waiting_answers', snap
        assert len(snap['pending_questions']) == 1
        iv.submit_answers(['是的，24 小时'])

        # Wait for open question confirmation
        deadline = time.time() + 10
        while time.time() < deadline and iv.snapshot()['state'] != 'waiting_open':
            time.sleep(0.05)
        snap = iv.snapshot()
        assert snap['state'] == 'waiting_open', snap
        iv.submit_answers(['默认'])

        # Wait for ready
        deadline = time.time() + 10
        while time.time() < deadline and iv.snapshot()['state'] != 'ready':
            time.sleep(0.05)
        snap = iv.snapshot()
        assert snap['state'] == 'ready', snap
        assert dest.is_dir()
        assert (dest / 'tools' / 'survivorship_check.py').is_file()
        review = load_package_review(dest)
        assert review['invariants_ok'] is True


if __name__ == '__main__':
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            fn()
            print(f'PASS: {name}')
    print('All UI tests passed!')
