import argparse
import json
import math
import sys

from . import __version__, petals


def parse_options(petal, action, tokens):
    """Validate CLI input before any files are opened or output is created."""
    spec = next(a for a in petals.BY_ID[petal]['actions'] if a['id'] == action)
    known = {o['name'] for o in spec['options']}
    if petal == 'audio' and action == 'checked_export':
        known.add('dither')
    options = {}
    for token in tokens:
        key, separator, value = token.partition('=')
        if not separator or not key.strip():
            raise ValueError('Use key=value for each option.')
        if key in options:
            raise ValueError(f'Duplicate option {key}. Supply it only once.')
        if key in {'path', 'action'}:
            raise ValueError(f'{key} is a positional argument, not an option.')
        # Other petals also support advanced options outside the web form.
        if petal == 'audio' and key not in known:
            raise ValueError(f'Unknown audio option {key}. Choose from {", ".join(sorted(known))}.')
        if key in {'width', 'degrees', 'bits', 'rate', 'factor', 'shift'}:
            try:
                number = float(value)
                if not math.isfinite(number):
                    raise ValueError
                if key in {'width', 'degrees', 'bits', 'rate'}:
                    value = int(value)
                else:
                    value = number
            except ValueError:
                raise ValueError(f'Invalid number for {key}.') from None
        options[key] = value
    return options


def main(argv=None):
    parser = argparse.ArgumentParser(prog='convert-flower', description='Drop in a file, see what it really is, and turn it into what you need.')
    parser.add_argument('--version', action='version', version=__version__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('petals', help='list the petals and what each can do')
    p = sub.add_parser('identify', help='say what a file really is, whatever its name claims')
    p.add_argument('file')
    p = sub.add_parser('compare-json', help='save a JSON change report beside the first file')
    p.add_argument('before')
    p.add_argument('after')
    p = sub.add_parser('check-join', help='check for one lookup match per CSV or TSV record',
                       description='Check a nonempty source against a lookup table without exporting rows.')
    p.add_argument('source')
    p.add_argument('lookup')
    p.add_argument('--key', required=True, help='source column name')
    p.add_argument('--other-key', help='lookup column name if different')
    p.add_argument('--expected-column', help='source column with independently confirmed values')
    p.add_argument('--actual-column', help='lookup column to compare with --expected-column')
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
    if args.command == 'compare-json':
        from . import data
        result = data.run(dict(action='compare_json', path=args.before, other=args.after))
        if result['status'] == 'completed':
            details = result['details']
            details['reported_changes'] = len(details.pop('changes'))
        print(json.dumps(result, indent=2))
        return 0 if result['status'] == 'completed' else 1
    if args.command == 'check-join':
        from . import data
        result = data.run(dict(action='check_join', path=args.source, other=args.lookup,
                               key=args.key, other_key=args.other_key,
                               expected_column=args.expected_column, actual_column=args.actual_column))
        print(json.dumps(result, indent=2))
        return 0 if result['status'] == 'completed' else 1
    if args.command == 'identify':
        result = petals.identify_file(args.file)
        result['petals'] = petals.petals_for(args.file)
    else:
        try:
            options = parse_options(args.command, args.action, args.options)
        except ValueError as error:
            result = {'status': 'problem', 'problem': str(error)}
        else:
            result = petals.run(args.command, args.action, args.file, options)
    print(json.dumps(result, indent=2, default=str))
    return 0 if result.get('status') != 'problem' else 1


if __name__ == '__main__':
    sys.exit(main())
