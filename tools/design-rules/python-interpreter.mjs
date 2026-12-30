// THE INTERPRETER IS RESOLVED, NOT GUESSED FROM A FIXED NAME.
//
// On 2026-12-19 four gate rows reported "no interpreter at the declared floor" and exited 78. The
// interpreter was installed the whole time: `uv` keeps a managed CPython at
// ~/.local/share/uv/python/cpython-3.12-*/bin/python3.12 and it is not on PATH. Four rows called the
// product blocked by the machine when the machine had it, which is the same defect as a gate that
// measures nothing: a premise nobody tested.
//
// So: PATH first (a developer's own venv wins), then `uv python find <floor>`, and every candidate is
// asked its version rather than trusted by its name.
import { execFileSync } from 'node:child_process';

const versionOf = (command) => {
  try {
    return execFileSync(command, ['-c', 'import sys;print("%d.%d.%d"%sys.version_info[:3])'], {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim();
  } catch {
    return null;
  }
};

const fromUv = (wanted) => {
  for (const uv of ['uv', '/usr/local/bin/uv']) {
    try {
      const path = execFileSync(uv, ['python', 'find', wanted], {
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'ignore'],
      }).trim();
      if (path) return path;
    } catch {
      // uv is absent or has no managed build of that version
    }
  }
  return null;
};

/** Every interpreter this box can offer at or above `floor`, with the version each one reports. */
export function resolvePython(floor) {
  const wanted = String(floor).replace(/[^0-9.]/g, '');
  const [wantMajor, wantMinor] = wanted.split('.').map(Number);
  const names = ['python3.13', 'python3.12', 'python3.11', 'python3.10', 'python3'];
  const uvPath = fromUv(wanted);
  const candidates = [...new Set([...names, ...(uvPath ? [uvPath] : [])])];
  const found = candidates.map((c) => [c, versionOf(c)]).filter(([, v]) => v);
  const atFloor = found.find(([, v]) => {
    const [major, minor] = v.split('.').map(Number);
    return major > wantMajor || (major === wantMajor && minor >= wantMinor);
  });
  return {
    found,
    reported: found.map(([c, v]) => `${c} ${v}`).join(', ') || 'no python3 on PATH and no uv build',
    atFloor,
    wanted,
  };
}

/** True when `command` can import every module named. */
export function hasModules(command, modules) {
  try {
    execFileSync(command, ['-c', `import ${modules.join(', ')}`], {
      stdio: ['ignore', 'pipe', 'ignore'],
    });
    return true;
  } catch {
    return false;
  }
}
