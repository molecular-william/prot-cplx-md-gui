"""Run the dashboard from a checkout or an installed distribution."""
from __future__ import annotations

import argparse
import os

from .app import create_app
from .config import load_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Complex MD dashboard (Martini 3 coarse-grained validation).')
    parser.add_argument('--host', default=os.environ.get('PROT_CPLX_HOST', '127.0.0.1'))
    parser.add_argument('--port', type=int, default=int(os.environ.get('PROT_CPLX_PORT', '5010')))
    parser.add_argument('--no-worker', action='store_true', help='serve the interface without executing queued runs')
    args = parser.parse_args(argv)
    config = load_config(worker=not args.no_worker)
    app = create_app(config)
    print(f'Complex MD dashboard: http://{args.host}:{args.port}')
    app.run(host=args.host, port=args.port, debug=False, use_reloader=False, threaded=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
