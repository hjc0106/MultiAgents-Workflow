"""Command line: interview a human, then emit a runnable team package."""
import argparse
import json
from pathlib import Path

from .presets import available
from .session import Interview


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config', type=Path, help='interview configuration (JSON)')
    parser.add_argument('--package', type=Path, required=True,
                        help='directory to create for the generated team package')
    parser.add_argument('--preset', default='generic-team',
                        help='domain preset: ' + ', '.join(available()))
    args = parser.parse_args(argv)
    try:
        config = json.loads(args.config.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        parser.error(f'could not read configuration {args.config}: {error}')
    for key in ('root', 'public', 'agent'):
        if key not in config:
            parser.error(f'missing required configuration key: {key}')
    result = Interview(config, args.package, preset=args.preset).run()
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return 0 if result['status'] == 'ready' else 1
