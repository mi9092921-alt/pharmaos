"""Every API route, and whether any test names its path.

THE DEFECT THIS EXISTS FOR: 57 of 292 routes had no test naming their path. Round 2 registered five
routes and all five answered 500 over HTTP, because the services called session.commit() themselves
and every test called the service directly, where commit is allowed. A service test proves the
service; only a route test proves the route.

WHAT IT CANNOT SEE, stated rather than implied: this matches the route's path as a literal string in
the test tree. A route whose URL is assembled from parts counts as uncovered while being covered, so
the count is a FLOOR on coverage and a CEILING on the uncovered list. That is why the gate ratchets
instead of demanding zero.
"""
import json
import os
import re

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
ROUTERS = os.path.join(REPO, 'apps/api/src/pharmaos_api/routers')
TESTS = os.path.join(REPO, 'apps/api/tests')
DECOR = re.compile(r'@router\.(get|post|put|patch|delete)\(\s*[\'"]([^\'"]*)[\'"]')
PREFIX = re.compile(r'APIRouter\(([^)]*)\)')
PREFIX_ARG = re.compile(r'prefix\s*=\s*[\'"]([^\'"]*)[\'"]')


def main():
    tests = []
    for dp, _, fns in os.walk(TESTS):
        for fn in fns:
            if fn.endswith('.py'):
                tests.append(open(os.path.join(dp, fn), encoding='utf8', errors='ignore').read())
    blob = '\n'.join(tests)
    routes = []
    for fn in sorted(os.listdir(ROUTERS)):
        if not fn.endswith('.py'):
            continue
        src = open(os.path.join(ROUTERS, fn), encoding='utf8', errors='ignore').read()
        prefix = ''
        m = PREFIX.search(src)
        if m:
            pm = PREFIX_ARG.search(m.group(1))
            if pm:
                prefix = pm.group(1)
        for method, path in DECOR.findall(src):
            full = (prefix.rstrip('/') + '/' + path.lstrip('/')).rstrip('/') or '/'
            full = re.sub(r'/+', '/', full)
            routes.append({'file': fn, 'method': method.upper(), 'path': full})
    # A path with a parameter is matched as a pattern, not as a literal: tests build these with
    # f-strings, and a literal match called 101 routes uncovered where the real figure is far lower.
    def covered(path):
        pattern = re.escape(path).replace(r'\{', '{').replace(r'\}', '}')
        pattern = re.sub(r'\{[^}]*\}', '[^\'"]*', pattern)
        return re.search(pattern, blob) is not None

    uncovered = [r for r in routes if not covered(r['path'])]
    print(json.dumps({
        'routes': len(routes),
        'covered': len(routes) - len(uncovered),
        'uncovered': uncovered,
    }, ensure_ascii=False))


if __name__ == '__main__':
    main()
