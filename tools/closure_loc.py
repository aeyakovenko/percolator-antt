#!/usr/bin/env python3
# Per-theorem declaration closure, one rule for AnTT and Lean (supersedes the earlier LOC scripts,
# lean_tloc.py, which linked across files with no import bound and read comments):
#   * comments are stripped before scanning a declaration;
#   * an identifier links (by its last dotted component) to every declaration of that name in the declaration's
#     own file (if any there: a same-file declaration shadows the rest) or else in a file of its file's
#     transitive import closure (AnTT: `from M use` lines and qualified
#     `a.b.M.name` references; Lean: `import`);
#   * a dotted identifier whose head is a local (`h.symm`, `v.cs`: not a namespace / module root) is a projection
#     or dot-call and is not followed (this under-counts Lean's generalized field notation: conservative for Lean);
#   * a declaration counts its lines up to the next one, trailing blank / comment lines trimmed.
# Over-approximates where names collide inside the import closure (both sides).
#   python3 closure_loc.py antt SVM_ANTT_DIR PERC_ANTT_DIR Module:theorem ...
#   python3 closure_loc.py lean PERCOLATOR_LEAN_DIR LEAN_SVM_DIR REV theorem ...
# Prints: theorem | own lines | closure in the program repo | closure in the runtime / compiler library | decls
import re, sys, json, subprocess
def git(d, *a): return subprocess.run(['git', '-C', d] + list(a), capture_output=True, text=True).stdout
mode = sys.argv[1]; files = {}   # module -> (side, text)
if mode == 'antt':
    import glob, os
    sv, pr = sys.argv[2:4]; names = sys.argv[4:]
    for side, root, pre in (('lib', sv, 'svm'), ('repo', pr, 'perc')):
        for f in glob.glob(root + '/src/**/*.antt', recursive=True):
            files[pre + '.' + os.path.relpath(f, root + '/src')[:-5].replace('/', '.')] = (side, open(f).read())
    def strip(t): return re.sub(r'--.*', '', t)
    def imports(m, t):
        out = set(re.findall(r'^from\s+(\S+)\s+use', t, re.M))
        for q in re.findall(r"\b((?:perc|svm)(?:\.[\w'\-]+)+)", t):
            ps = q.split('.')
            for k in range(len(ps), 1, -1):
                if '.'.join(ps[:k]) in files: out.add('.'.join(ps[:k])); break
        return out
    hdr = lambda l: re.match(r'^((?:unfoldable|abbrev|instance) )*(?:pub )?(?:record |data |ruleset )?([^\s\-][^\s]*) :', l) or re.match(r'^(pub )(?:record|data|ruleset) ([^\s]+)', l)
    tok = re.compile(r"[A-Za-z_][\w'\-.]*")
    roots = {'perc', 'svm', 'std', 'native', 'Prim'}
else:
    pl, ls, rev = sys.argv[2:5]; names = sys.argv[5:]
    srev = [p['rev'] for p in json.loads(git(pl, 'show', rev + ':lake-manifest.json'))['packages'] if 'lean-svm' in p['url']][0]
    for side, d, r, top in (('repo', pl, rev, 'Percolator'), ('lib', ls, srev, 'LeanSVM')):
        for f in git(d, 'ls-tree', '-r', '--name-only', r, top).split():
            if f.endswith('.lean'): files[f[:-5].replace('/', '.')] = (side, git(d, 'show', r + ':' + f))
    def strip(t):
        out, i, depth = [], 0, 0
        while i < len(t):
            if t.startswith('/-', i): depth += 1; i += 2
            elif depth and t.startswith('-/', i): depth -= 1; i += 2
            elif depth: out.append('\n' if t[i] == '\n' else ''); i += 1
            else: out.append(t[i]); i += 1
        return re.sub(r'--.*', '', ''.join(out))
    def imports(m, t): return set(re.findall(r'^import\s+(\S+)', t, re.M))
    hdrre = re.compile(r'^(?:@\[[^\]]*\]\s*)?(?:private |protected |noncomputable |partial |unsafe )*(?:theorem|lemma|def|abbrev|structure|inductive|instance|class)\s+([^\s:({\[]+)')
    hdr = lambda l: (lambda m: m and type('M', (), {'group': lambda s, k: m.group(1)})())(hdrre.match(l))
    tok = re.compile(r"[A-Za-z_][A-Za-z0-9_'.]*")
    roots = None
decl, byname = {}, {}
for m, (side, t) in files.items():
    raw = t.split('\n'); s = strip(t).split('\n')
    st = [(i, h.group(2)) for i, h in ((i, hdr(l)) for i, l in enumerate(raw)) if h]
    for k, (i, name) in enumerate(st):
        j = st[k + 1][0] if k + 1 < len(st) else len(raw)
        while j > i + 1 and s[j - 1].strip() == '': j -= 1
        key = m + ':' + name
        decl[key] = (side, j - i, ' '.join(s[i:j])); byname.setdefault(name.split('.')[-1], []).append(key)
if roots is None:   # Lean: namespaces and module path components
    roots = {c for m in files for c in m.split('.')}
    for _, t0 in files.values(): roots |= set(re.findall(r'^\s*namespace\s+([\w.]+)', t0, re.M))
    roots |= {k.split(':')[1].split('.')[0] for k in decl if '.' in k.split(':')[1]}
    roots = {r.split('.')[0] for r in roots}
def target(w):    # a dotted name off a local (`h.symm`, `v.cs`) is a projection: not followed
    w = w.rstrip('.'); ps = w.split('.')
    return ps[-1] if len(ps) == 1 or ps[0] in roots else None
imp = {m: imports(m, files[m][1]) & set(files) for m in files}
clo = {}
def iclose(m):
    if m not in clo:
        seen, todo = set(), [m]
        while todo:
            x = todo.pop()
            if x not in seen: seen.add(x); todo += imp[x]
        clo[m] = seen
    return clo[m]
def closure(k):
    seen, todo = set(), [k]
    while todo:
        x = todo.pop()
        if x in seen: continue
        seen.add(x); ok = iclose(x.split(':')[0])
        for w in set(tok.findall(decl[x][2])):
            cs = [c for c in byname.get(target(w), []) if c.split(':')[0] in ok]
            here = [c for c in cs if c.split(':')[0] == x.split(':')[0]]
            todo += [c for c in (here or cs) if c not in seen]
    return seen
for n in names:
    ks = [n] if n in decl else [k for k in decl if decl[k][0] == 'repo' and k.split(':')[1].split('.')[-1] == n]
    if not ks: print(n, '?'); continue
    c = closure(ks[0])
    rp = sum(decl[x][1] for x in c if decl[x][0] == 'repo'); lb = sum(decl[x][1] for x in c if decl[x][0] == 'lib')
    print(f"{n} | {decl[ks[0]][1]} | {rp} | {lb} | {len(c)}")
