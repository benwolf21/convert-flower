import argparse
import json
import sys

from . import __version__, petals


def main(argv=None):
    parser = argparse.ArgumentParser(prog='convert-flower', description='Drop in a file, see what it really is, and turn it into what you need.')
    parser.add_argument('--version', action='version', version=__version__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('petals', help='list the petals and what each can do')
    p = sub.add_parser('identify', help='say what a file really is, whatever its name claims')
    p.add_argument('file')
    p = sub.add_parser('serve', help='open the flower in your browser')
    p.add_argument('--port', type=int, default=8765)
    p.add_argument('--no-browser', action='store_true')
    for petal in petals.PETALS:
        p = sub.add_parser(petal['id'], help=petal['title'] + ': ' + ', '.join(a['id'] for a in petal['actions']))
        p.add_argument('action', choices=[a['id'] for a in petal['actions']])
        p.add_argument('file')
        p.add_argument('options', nargs='*', metavar='key=value')
    args = parser.parse_args(argv)
    if args.command == 'serve':
        from .web import serve
        return serve(args.port, open_browser=not args.no_browser)
    if args.command == 'petals':
        for petal in petals.PETALS:
            print('%-12s %s' % (petal['id'], ', '.join(a['id'] for a in petal['actions'])))
        return 0
    if args.command == 'identify':
        result = petals.identify_file(args.file)
        result['petals'] = petals.petals_for(args.file)
    else:
        options = dict(o.split('=', 1) for o in args.options)
        result = petals.run(args.command, args.action, args.file, options)
    print(json.dumps(result, indent=2, default=str))
    return 0 if result.get('status') != 'problem' else 1


if __name__ == '__main__':
    sys.exit(main())
