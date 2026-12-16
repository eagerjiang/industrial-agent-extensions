"""Installed compatibility entry. Only run the adapter from the project's verified pack."""
import argparse
from pathlib import Path
import runpy
import sys

import industry
from workspace_data import business_root


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--business-root', required=True, type=Path)
    args, _ = parser.parse_known_args()
    result = industry.run('check', business_root(args.business_root), {})
    if result['errors'] or result['plan']['industry'] != 'gravure' or 'resource' not in result:
        raise ValueError('请先同步并校验当前工程的凹印行业包')
    adapter = Path(result['resource']['directory']) / 'scripts/gravure_demo.py'
    runpy.run_path(str(adapter), run_name='__main__')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
