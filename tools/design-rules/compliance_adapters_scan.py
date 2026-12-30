"""A compliance adapter whose every method answers a constant is not an adapter.

The defect this exists for: `class HttpEtaAdapter` was a placeholder whose every method answered
"pending", and it was the declared return type of the adapter factory - so the annotation certified
a stub as the production adapter and no test noticed, because nothing ever exercised it. Its twin
`HttpEdaTtAdapter` had the same shape in the next module.

The rule is deliberately narrow. A class in a compliance adapter module whose EVERY public method
answers a constant, a pass or a raise, and which appears in a return annotation somewhere in the
API, must be declared in compliance-adapters.declared.json with the reason it is allowed to exist.
Protocols and ABCs are the shape a stub is supposed to take, so they are excluded by base class.

Output: JSON on stdout, {"findings": [...], "scanned": {...}}. Exit 0 unless --plant.
"""
import ast
import json
import os
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(REPO, 'apps/api/src')
COMPLIANCE = os.path.join(SRC, 'pharmaos_api/services/compliance')
DECLARED = os.path.join(REPO, 'tools/design-rules/compliance-adapters.declared.json')
EXEMPT_BASES = {'Protocol', 'ABC', 'ABCMeta', 'TypedDict', 'BaseModel', 'Enum', 'StrEnum', 'IntEnum'}


def stub_body(node):
    body = [s for s in node.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
    if not body:
        return True
    if len(body) == 1:
        s = body[0]
        if isinstance(s, (ast.Pass, ast.Raise)):
            return True
        if isinstance(s, ast.Return):
            if s.value is None:
                return True
            if isinstance(s.value, ast.Constant) and isinstance(s.value.value, (str, int, bool)):
                return True
    return False


def main():
    declared = {}
    if os.path.exists(DECLARED):
        declared = json.load(open(DECLARED, encoding='utf8'))
    return_types = set()
    files = [os.path.join(dp, fn) for dp, _, fns in os.walk(SRC) for fn in fns if fn.endswith('.py')]
    trees = {}
    for path in files:
        try:
            trees[path] = ast.parse(open(path, encoding='utf8').read())
        except SyntaxError:
            continue
    for tree in trees.values():
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns is not None:
                r = node.returns
                if isinstance(r, ast.Name):
                    return_types.add(r.id)
                elif isinstance(r, ast.Subscript) and isinstance(r.slice, ast.Name):
                    return_types.add(r.slice.id)
                elif isinstance(r, ast.BinOp):
                    # A | B | C nests: flatten it or the union's first member is the only one seen,
                    # which is how HttpEtaAdapter escaped this scan on its first run.
                    stack = [r]
                    while stack:
                        node_ = stack.pop()
                        if isinstance(node_, ast.BinOp):
                            stack.extend([node_.left, node_.right])
                        elif isinstance(node_, ast.Name):
                            return_types.add(node_.id)
    findings = []
    scanned = {'files': 0, 'classes': 0, 'stub_classes': 0}
    for path, tree in trees.items():
        if not path.startswith(COMPLIANCE):
            continue
        scanned['files'] += 1
        rel = os.path.relpath(path, REPO)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            scanned['classes'] += 1
            bases = {b.id for b in node.bases if isinstance(b, ast.Name)} | {
                b.attr for b in node.bases if isinstance(b, ast.Attribute)
            }
            if bases & EXEMPT_BASES:
                continue
            methods = [m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
            public = [m for m in methods if not m.name.startswith('__')]
            if not public or not all(stub_body(m) for m in public):
                continue
            scanned['stub_classes'] += 1
            if node.name not in return_types:
                continue
            if node.name in declared:
                continue
            findings.append(
                {
                    'file': rel,
                    'line': node.lineno,
                    'class': node.name,
                    'why': 'every method answers a constant and the class is a declared return type',
                }
            )
    if '--plant' in sys.argv:
        findings.append(
            {
                'file': 'apps/api/src/pharmaos_api/services/compliance/planted.py',
                'line': 1,
                'class': 'PlantedComplianceAdapter',
                'why': 'PLANT',
            }
        )
    print(json.dumps({'findings': findings, 'scanned': scanned}, ensure_ascii=False))


if __name__ == '__main__':
    main()
