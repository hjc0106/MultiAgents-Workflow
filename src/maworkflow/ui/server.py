"""Zero-dependency local HTTP workbench server and ``maw-ui`` CLI."""
from __future__ import annotations

import argparse
import base64
import json
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from maworkflow.intake import presets
from .bridge import (
    TeamRunTracker,
    WebInterview,
    list_packages,
    load_package_review,
    save_and_rerender_package,
)
from .profiles import (
    DEFAULT_PROFILE_PATH,
    build_agent_config,
    load_profile,
    public_profile_view,
    save_profile,
    test_connection,
)

STATIC_DIR = Path(__file__).resolve().parent / 'static'


class WorkbenchState:
    """In-memory controller shared across HTTP requests."""

    def __init__(self, workspace: Path, profile_path: Path = DEFAULT_PROFILE_PATH):
        self.workspace = Path(workspace).resolve()
        self.profile_path = Path(profile_path).resolve()
        self.workbench_dir = self.workspace / '.maw-workbench'
        self.inputs_dir = self.workbench_dir / 'inputs'
        self.packages_dir = self.workbench_dir / 'packages'
        self.runs_dir = self.workbench_dir / 'runs'
        for d in (self.inputs_dir, self.packages_dir, self.runs_dir):
            d.mkdir(parents=True, exist_ok=True)

        self._lock = threading.Lock()
        self.interview: WebInterview | None = None
        self.runner: TeamRunTracker | None = None

    def get_profile(self) -> dict[str, Any]:
        return load_profile(self.profile_path)

    def info(self) -> dict[str, Any]:
        return {
            'workspace': str(self.workspace),
            'default_public': str(self.inputs_dir / 'default'),
            'packages_dir': str(self.packages_dir),
            'runs_dir': str(self.runs_dir),
            'presets': [
                {
                    'id': name,
                    'label': '直播用户行为分析（含 4 个自动防作弊检查脚本）' if name == 'live-analytics'
                             else '通用多智能体协作骨架（适用科研/研发/通用分析）',
                }
                for name in presets.available()
            ],
        }


def make_handler(state: WorkbenchState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Keep terminal output tidy
            return

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK):
            body = json.dumps(payload, ensure_ascii=False, default=str).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, path: Path):
            body = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def _read_body(self) -> dict[str, Any]:
            length = int(self.headers.get('Content-Length') or 0)
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode('utf-8'))

        def do_GET(self):  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)
            try:
                if path in ('/', '/index.html'):
                    return self._send_html(STATIC_DIR / 'index.html')
                if path == '/api/info':
                    return self._send_json(state.info())
                if path == '/api/profile':
                    return self._send_json(public_profile_view(state.get_profile()))
                if path == '/api/inputs/list':
                    folder = Path((query.get('dir') or [str(state.inputs_dir / 'default')])[0]).expanduser()
                    files = []
                    if folder.is_dir():
                        for item in sorted(folder.iterdir()):
                            if item.is_file():
                                files.append({'name': item.name, 'size': item.stat().st_size})
                    return self._send_json({'dir': str(folder), 'exists': folder.is_dir(), 'files': files})
                if path == '/api/interview/status':
                    with state._lock:
                        iv = state.interview
                    if iv is None:
                        return self._send_json({'active': False, 'state': 'idle'})
                    snap = iv.snapshot()
                    snap['active'] = True
                    return self._send_json(snap)
                if path == '/api/packages':
                    found = list_packages(state.packages_dir)
                    # Also discover packages directly under workspace (depth <= 2)
                    seen = {p['path'] for p in found}
                    for p in list_packages(state.workspace):
                        if p['path'] not in seen and '.maw-workbench' not in p['path']:
                            found.append(p)
                            seen.add(p['path'])
                    return self._send_json({'packages': found})
                if path == '/api/run/status':
                    with state._lock:
                        runner = state.runner
                    if runner is None:
                        return self._send_json({'active': False, 'state': 'idle'})
                    snap = runner.snapshot()
                    snap['active'] = True
                    return self._send_json(snap)
                self._send_json({'error': f'未知路径: {path}'}, status=HTTPStatus.NOT_FOUND)
            except Exception as exc:  # noqa: BLE001
                self._send_json({'error': str(exc)}, status=HTTPStatus.BAD_REQUEST)

        def do_POST(self):  # noqa: N802
            path = urllib.parse.urlparse(self.path).path
            try:
                body = self._read_body()
                if path == '/api/profile':
                    saved = save_profile(body, state.profile_path)
                    return self._send_json(public_profile_view(saved))

                if path == '/api/profile/test':
                    profile = save_profile(body, state.profile_path) if body else state.get_profile()
                    live = bool(body.get('live_probe', True)) if isinstance(body, dict) else True
                    result = test_connection(profile, live_probe=live)
                    return self._send_json(result)

                if path == '/api/inputs/upload':
                    target_dir = Path(body.get('dir') or (state.inputs_dir / 'default')).expanduser()
                    target_dir.mkdir(parents=True, exist_ok=True)
                    filename = Path(body.get('filename') or '').name
                    if not filename:
                        raise ValueError('缺少文件名')
                    content_b64 = body.get('content_base64')
                    if content_b64 is not None:
                        raw_bytes = base64.b64decode(content_b64)
                        (target_dir / filename).write_bytes(raw_bytes)
                    else:
                        (target_dir / filename).write_text(body.get('content', ''), encoding='utf-8')
                    return self._send_json({'ok': True, 'dir': str(target_dir.resolve()), 'filename': filename})

                if path == '/api/interview/start':
                    profile = state.get_profile()
                    agent = build_agent_config(profile, unattended=False)
                    public_dir = Path(body.get('public') or (state.inputs_dir / 'default')).expanduser().resolve()
                    public_dir.mkdir(parents=True, exist_ok=True)
                    preset = body.get('preset') or 'live-analytics'
                    pkg_name = (body.get('package_name') or f'team-{time.strftime("%Y%m%d-%H%M%S")}').strip()
                    pkg_name = ''.join(c if c.isalnum() or c in ('-', '_') else '-' for c in pkg_name) or 'team'
                    destination = state.packages_dir / pkg_name
                    if destination.exists():
                        destination = state.packages_dir / f'{pkg_name}-{int(time.time()) % 10000}'
                    interview_root = state.runs_dir / f'intake-{destination.name}'
                    config = {
                        'root': str(interview_root),
                        'public': str(public_dir),
                        'max_turns': int(body.get('max_turns') or 12),
                        'agent': agent,
                    }
                    iv = WebInterview(
                        config,
                        destination,
                        preset=preset,
                        initial_goal=body.get('initial_goal', ''),
                    )
                    with state._lock:
                        if state.interview is not None:
                            state.interview.stop()
                        state.interview = iv
                    iv.start_async()
                    return self._send_json(iv.snapshot())

                if path == '/api/interview/answer':
                    with state._lock:
                        iv = state.interview
                    if iv is None:
                        raise ValueError('当前没有进行中的访谈')
                    answers = body.get('answers')
                    if not isinstance(answers, list):
                        raise ValueError('answers 必须是字符串数组')
                    iv.submit_answers([str(a) for a in answers])
                    return self._send_json({'ok': True})

                if path == '/api/interview/stop':
                    with state._lock:
                        iv = state.interview
                    if iv is not None:
                        iv.stop()
                    return self._send_json({'ok': True})

                if path == '/api/package/load':
                    pkg_path = body.get('path')
                    if not pkg_path:
                        raise ValueError('缺少团队包路径')
                    return self._send_json(load_package_review(Path(pkg_path)))

                if path == '/api/package/save':
                    pkg_path = body.get('path')
                    spec_data = body.get('spec')
                    if not pkg_path or not isinstance(spec_data, dict):
                        raise ValueError('缺少 path 或 spec 数据')
                    overrides = body.get('config_overrides') if isinstance(body.get('config_overrides'), dict) else None
                    updated = save_and_rerender_package(Path(pkg_path), spec_data, config_overrides=overrides)
                    return self._send_json(updated)

                if path == '/api/run/start':
                    pkg_path = Path(body.get('path') or '').resolve()
                    cfg_path = pkg_path / 'config.json'
                    if not cfg_path.is_file():
                        raise FileNotFoundError(f'团队包缺少 config.json: {pkg_path}')
                    cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
                    # Always refresh agent from current UI profile unless caller explicitly keeps existing
                    if body.get('use_ui_profile', True):
                        cfg['agent'] = build_agent_config(state.get_profile(), unattended=True)
                    if body.get('wall_seconds'):
                        cfg['wall_seconds'] = int(body['wall_seconds'])
                    if body.get('public'):
                        cfg['public'] = str(Path(body['public']).expanduser().resolve())
                    run_name = f'{pkg_path.name}-{time.strftime("%Y%m%d-%H%M%S")}'
                    cfg['root'] = str((state.runs_dir / run_name).resolve())
                    tracker = TeamRunTracker(pkg_path, cfg)
                    with state._lock:
                        state.runner = tracker
                    tracker.start_async()
                    return self._send_json(tracker.snapshot())

                if path == '/api/run/file':
                    with state._lock:
                        runner = state.runner
                    if runner is None:
                        raise ValueError('当前没有运行记录')
                    rel_path = body.get('rel_path') or ''
                    return self._send_json({'rel_path': rel_path, 'content': runner.read_file(rel_path)})

                self._send_json({'error': f'未知接口: {path}'}, status=HTTPStatus.NOT_FOUND)
            except Exception as exc:  # noqa: BLE001
                self._send_json({'error': str(exc)}, status=HTTPStatus.BAD_REQUEST)

    return Handler


def create_server(host: str = '127.0.0.1', port: int = 8765, *,
                  workspace: Path | None = None,
                  profile_path: Path = DEFAULT_PROFILE_PATH) -> tuple[ThreadingHTTPServer, WorkbenchState]:
    state = WorkbenchState(workspace or Path.cwd(), profile_path=profile_path)
    server = ThreadingHTTPServer((host, port), make_handler(state))
    return server, state


def main(argv=None):
    parser = argparse.ArgumentParser(description='MultiAgents-Workflow 本地可视化工作台（面向新手的 4 步引导界面）')
    parser.add_argument('--host', default='127.0.0.1', help='监听地址（默认 127.0.0.1）')
    parser.add_argument('--port', type=int, default=8765, help='监听端口（默认 8765）')
    parser.add_argument('--workspace', type=Path, default=Path.cwd(), help='工作目录（默认当前目录）')
    parser.add_argument('--no-browser', action='store_true', help='启动后不自动打开浏览器')
    args = parser.parse_args(argv)

    server, _ = create_server(args.host, args.port, workspace=args.workspace)
    actual_port = server.server_address[1]
    url = f'http://{args.host}:{actual_port}'
    print(f'MultiAgents-Workflow 工作台已启动: {url}')
    print('按 Ctrl-C 停止服务。')
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\n已停止 MultiAgents-Workflow 工作台。')
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
