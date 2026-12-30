#!/usr/bin/env python3
"""Gate: every attribute a router reads off a request body must exist on that body's pydantic model.

Written after PatchShortageIn answered AttributeError on every PATCH because the handler read
override_name_mismatch and the model never declared it. Reads pydantic models out of the AST, so it
needs no database and no import of the app.

PROVED TO FIRE, 2026-12-19, on f0ee4984 - and the proof found a defect in this file. Removed the field
`override_name_mismatch` from `PatchShortageIn` in apps/api/src/pharmaos_api/routers/shortages.py, leaving
`patch_shortage()` reading it:

    1 attribute read(s) missing from a pydantic body model (377 attribute read(s) checked across 112 handler(s)
    with a resolved body model, 1034 model(s) in the package)
       routers/shortages.py:278 patch_shortage(): body:PatchShortageIn.override_name_mismatch
                                                            exit 0   <-- the defect

It found the exact attribute - file, line, function, model - and EXITED 0. check:body-attr was green on the defect
it exists to catch. Fixed in the same commit (findings now exit 1; the same plant prints the same two lines and
exits 1, and the clean tree prints "0 ... of 377 checked across 112 handlers" and exits 0).

THE OTHER ARM, measured in the same session: the clean tree printed "0 attribute read(s) missing from a pydantic
body model (381 attribute read(s) checked across 113 handler(s) with a resolved body model, 1037 model(s) in the
package)" and exited 0. Both arms, one gate - planted 1 and exited 1, clean 0 and exited 0.
"""
import ast, pathlib
# THE ROOT IS DERIVED, NOT HARDCODED. The first version pointed at /tmp/pharmaos - one lane's checkout - so on any
# other tree it walked nothing and printed "0 attribute read(s) missing", which is the "0 in 0 files" defect with
# the check that exists to catch 500s. It resolves from this file's own location now, and refuses when the
# directory is missing rather than reporting a clean sweep of nothing.
root = pathlib.Path(__file__).resolve().parents[2] / 'apps/api/src/pharmaos_api'
if not root.is_dir():
    print(f'FAIL: {root} does not exist, so this check examined nothing. That is not a clean package.')
    raise SystemExit(1)
names = {}; bases = {}; methods = {}
for p in root.rglob('*.py'):
    try: t = ast.parse(p.read_text())
    except SyntaxError: continue
    for n in ast.walk(t):
        if isinstance(n, ast.ClassDef):
            f = set(); m = set()
            for st in n.body:
                if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name): f.add(st.target.id)
                elif isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)): m.add(st.name)
            names.setdefault(n.name, set()).update(f)
            methods.setdefault(n.name, set()).update(m)
            bases[n.name] = [b.id for b in n.bases if isinstance(b, ast.Name)]
def walk(name, seen=None):
    seen = seen or set()
    if name in seen or name not in names: return set(), set()
    seen.add(name); f=set(names[name]); m=set(methods[name])
    for b in bases.get(name, []):
        bf, bm = walk(b, seen); f|=bf; m|=bm
    return f, m
def is_pydantic(name, seen=None):
    seen = seen or set()
    if name in seen: return False
    seen.add(name)
    if name in ('BaseModel','SQLModel'): return True
    return any(is_pydantic(b, seen) for b in bases.get(name, []))
problems=[]
handlers=0
reads=0
for p in sorted(root.rglob('*.py')):
    try: t = ast.parse(p.read_text())
    except SyntaxError: continue
    for fn in [n for n in ast.walk(t) if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))]:
        for arg in fn.args.args:
            ann=arg.annotation
            if ann is None: continue
            nm = ann.id if isinstance(ann,ast.Name) else (ann.value.id if isinstance(ann,ast.Attribute) and isinstance(ann.value,ast.Name) else None)
            if nm is None or nm not in names or not is_pydantic(nm): continue
            f,m = walk(nm)
            handlers+=1
            for node in ast.walk(fn):
                if isinstance(node,ast.Attribute) and isinstance(node.value,ast.Name) and node.value.id==arg.arg:
                    reads+=1
                    if node.attr not in f and node.attr not in m and node.attr not in ('model_dump','model_dump_json','model_copy','model_fields_set','dict','json','copy'):
                        problems.append(f"{p.relative_to(root)}:{node.lineno} {fn.name}(): {arg.arg}:{nm}.{node.attr}")
# THE DENOMINATOR, so a pass that examined nothing cannot read as a pass. `handlers` counts the functions that
# took a body parameter and whose model was resolved; `reads` counts the attributes checked on them.
print(f"{len(problems)} attribute read(s) missing from a pydantic body model "
      f"({reads} attribute read(s) checked across {handlers} handler(s) with a resolved body model, "
      f"{len(names)} model(s) in the package)")
if handlers == 0:
    print('FAIL: no handler with a resolvable body model was found, so this check examined nothing.')
    raise SystemExit(1)
for x in problems: print("  ", x)
# A FINDING THAT EXITS 0 IS NOT A GATE. Proved by removing `override_name_mismatch` from PatchShortageIn on
# 2026-12-19: this script printed the exact missing attribute and exited 0, so `check:body-attr` was green on the
# very defect it exists to catch. The denominator guard already refused an empty examination; this refuses a
# non-empty finding, which is the other half of the same rule.
if problems:
    raise SystemExit(1)
