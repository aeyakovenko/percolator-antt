#!/usr/bin/env python3
"""Write site/index.html, the page at percolator.crust.trade.

usage: python3 site/build.py [--check]

The benchmark drawings come from crust/benchmarks/withdrawal/results.json and the rules from crust/evidence/SPEC.md.
The page is one file with no scripts, images or outside requests, so it works under a strict content policy.
"""
import json
import re
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site/index.html"
REPO = "https://github.com/Solizardking/percolator-crust"
REPORTS = "https://github.com/Solizardking/Crust/blob/main/evidence/percolator-evidence-check"
R = json.loads((ROOT / "crust/benchmarks/withdrawal/results.json").read_text())
CRUST, LEAN = R["programs"]["crust"], R["programs"]["lean"]
RULES = re.findall(r"^- \*\*R-\d+ `\w+`\*\*: (.+)$", (ROOT / "crust/evidence/SPEC.md").read_text(), re.M)
assert CRUST["wrong_answers"] == LEAN["wrong_answers"] == 0 and R["crust_proof"] == "proved" and len(RULES) == 13


def flags(text):
    return f"{int(text, 16):0{R['cases']}b}"


def runs(on, wide, lift=lambda row: row):
    """SVG path of one-unit squares, merged along each row."""
    out = []
    for at in range(0, len(on), wide):
        for m in re.finditer("1+", on[at:at + wide]):
            out.append(f"M{m.start()} {lift(at // wide)}h{m.end() - m.start()}v1h-{m.end() - m.start()}z")
    return "".join(out)


def strip(program, name):
    blocks = "".join(f'<i class="{"m" if x == "1" else ""}"></i>' for x in program["math"])
    blocks += "<i class=x></i>" * (LEAN["cu_accepted"] - program["cu_accepted"])
    n, k = program["cu_accepted"], program["math"].count("1")
    return (f'<div class="row"><b>{name}</b><b class="n">{n} CU</b></div>'
            f'<div class="strip {name.lower()}" role="img" aria-label="{n} instructions, {k} of them the math">{blocks}</div>')


def field():
    ok, all_on = flags(R["accepted_bits"]), "1" * R["cases"]
    lift = lambda row: row + (row >= 30) + (row >= 60)
    half = ('<path d="M.44.08a.42.42 0 0 0 0 .84z" fill="#e76624"/><path d="M.56.08a.42.42 0 0 1 0 .84z" fill="#338ced"/>')
    return (f'<svg viewBox="0 0 50 82" role="img" aria-label="4,000 dots, one for each case. None is wrong.">'
            f'<defs><pattern id="d" width="1" height="1" patternUnits="userSpaceOnUse">{half}</pattern></defs>'
            f'<path d="{runs(all_on, 50, lift)}" fill="url(#d)" opacity=".36"/>'
            f'<path d="{runs(ok, 50, lift)}" fill="#131722"/><path d="{runs(ok, 50, lift)}" fill="url(#d)"/></svg>')


def broken():
    out = []
    for name, r in R["broken"].items():
        out.append(f'<figure><svg viewBox="0 0 50 80" role="img" aria-label="{r["wrong_answers"]:,} of 4,000 answers wrong">'
                   f'<path d="M0 0h50v80H0z" fill="url(#o)"/><path d="{runs(flags(r["wrong_bits"]), 50)}" fill="url(#w)"/></svg>'
                   f'<figcaption><b>{r["wrong_answers"]:,} caught</b>{escape(name.capitalize())}. Crust’s proof '
                   f'{"rejected it too" if r["crust_proof"] != "proved" else "let it through"}.</figcaption></figure>')
    return "".join(out)


STYLE = """
:root{color-scheme:dark;--bg:#090b12;--panel:#131722;--line:#283243;--green:#14f195;--purple:#9945ff;--text:#f2f5fb;--muted:#a9b4c3}
*{box-sizing:border-box;min-width:0}body{margin:0;background:radial-gradient(ellipse at 80% 0,#241139,transparent 42%),var(--bg);color:var(--text);font:16px/1.6 system-ui,sans-serif;overflow-x:clip}
a{color:var(--green)}main{max-width:1080px;margin:auto;padding:26px 22px 68px}
header{display:flex;justify-content:space-between;gap:18px;align-items:center;flex-wrap:wrap;font-weight:700}.mark{color:var(--green)}
.chip{border:1px solid #8467b4;border-radius:20px;padding:6px 13px;color:#e5d1ff;font-size:13px;font-weight:400}
h1{font-size:clamp(42px,8vw,86px);line-height:1.03;letter-spacing:-.06em;margin:48px 0 18px}h1 span{background:linear-gradient(90deg,var(--purple),var(--green));background-clip:text;color:transparent}
.lead{font-size:20px;max-width:750px;color:var(--muted)}
.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:30px 0}.card,section{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:22px}
.card strong{display:block;color:var(--green);font-size:38px;line-height:1.1}.card small{color:var(--muted);font-size:14px}
section{margin-top:22px}h2{margin:0 0 12px;font-size:26px;line-height:1.2;letter-spacing:-.02em}h3{margin:30px 0 6px;font-size:19px}p{margin:10px 0;max-width:76ch}
.note{border-left:3px solid var(--purple);padding:12px 16px;background:#1a172a;color:#e9dfff}
pre{overflow-x:auto;background:#090b12;border:1px solid var(--line);border-radius:10px;padding:14px 16px;font-size:14px}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:12px 10px 12px 0;border-bottom:1px solid var(--line)}th{color:var(--muted);font-weight:400;font-size:14px}td:last-child,th:last-child{text-align:right}td:last-child{font-weight:700}
ul,ol{padding-left:24px}li{margin:6px 0;max-width:76ch}ol.rules{margin-top:0;columns:2;column-gap:44px}ol.rules li{break-inside:avoid}
.links{display:flex;gap:12px;flex-wrap:wrap;margin-top:18px}.links a{text-decoration:none;border:1px solid var(--line);padding:11px 15px;border-radius:10px;background:#101724}
.row{display:flex;justify-content:space-between;align-items:baseline;margin-top:20px}.n{font-size:24px}
.strip{display:flex;gap:clamp(1px,.25vw,3px);align-items:center;height:62px}.strip i{flex:1;height:36px;border-radius:2px;opacity:.36}.strip .m{height:60px;opacity:1}.strip .x{opacity:0}
.crust i{background:#e76624}.lean i{background:#338ced}
.two{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,4fr);gap:36px;align-items:start}svg{display:block;width:100%;height:auto}
.four{display:grid;grid-template-columns:repeat(4,1fr);gap:22px;margin-top:18px}figure{margin:0}figcaption{color:var(--muted);font-size:14px;margin-top:10px}figcaption b{display:block;color:var(--text);font-size:20px}
.half{display:inline-block;width:.8em;height:.8em;border-radius:50%;background:linear-gradient(90deg,#e76624 50%,#338ced 50%)}.dim{opacity:.36}
footer{font-size:14px;color:var(--muted);padding-top:24px}
@media(max-width:760px){.cards{grid-template-columns:1fr}.card,section{padding:16px}.two{grid-template-columns:1fr}.four{grid-template-columns:1fr 1fr}ol.rules{columns:1}}
"""


def page():
    rules = "".join(f"<li>{escape(r[0].upper() + r[1:]).replace('R-13', 'Rule 13')}</li>" for r in RULES)
    paid = "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in (
        ("Ordinary request and settlement", "2,000"), ("Value rises while queued", "2,000"),
        ("Value falls while queued", "1,000"), ("Empty vault at settlement", "0"), ("Rounded payout", "1,600"),
        ("Full exit example", "8,000")))
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="description" content="Percolator × Crust: withdrawal rules proved in Lean, reproduced by outside testers, and one rule measured in Crust and Lean."><title>Percolator × Crust | Research Lab</title><style>{STYLE}</style></head><body>
<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs><pattern id="o" width="1" height="1" patternUnits="userSpaceOnUse"><circle cx=".5" cy=".5" r=".2" fill="#465063"/></pattern><pattern id="w" width="1" height="1" patternUnits="userSpaceOnUse"><circle cx=".5" cy=".5" r=".4" fill="#f2f5fb"/></pattern></defs></svg>
<main><header><div class="mark">Crust / Percolator</div><div class="chip">Research preview, local evidence</div></header>
<h1>Percolator<span> × Crust</span></h1>
<p class="lead">Can you trust a vault withdrawal? We write the rules down, prove them, run them against Percolator’s own code, and say what is still open.</p>
<div class="cards"><div class="card"><strong>{len(RULES)} of {len(RULES)}</strong><small>withdrawal rules proved, about a Lean model</small></div><div class="card"><strong>2</strong><small>outside testers reproduced the check, on macOS and Windows</small></div><div class="card"><strong>5,037</strong><small>runs of Percolator’s compiled programs in a local Solana VM</small></div></div>

<section><h2>One command runs the whole check</h2>
<p>The Evidence Check proves the rules in Lean, compares that model with a separate Crust model on 1,800 cases, and replays seven recorded results. It took about 12 seconds on a fresh copy. It needs Python, git and Lean 4.36.0, and no wallet.</p>
<pre>git clone -b crust {REPO}
cd percolator-crust
python3 crust/evidence_check.py</pre>
<h3>The {len(RULES)} rules</h3><p>To settle is to pay out a queued withdrawal. NAV is the vault’s total value. A slot is Solana’s clock tick.</p><ol class="rules">{rules}</ol>
<p class="note">These are proofs about a model that we wrote by reading Percolator’s source. They are not proofs about the deployed program, and no Percolator maintainer has reviewed the rules.</p>
<div class="links"><a href="{REPO}/blob/crust/crust/evidence/SPEC.md">Rules with their Lean statements</a><a href="{REPO}/blob/crust/crust/evidence_check.py">The check</a></div></section>

<section><h2>Other people ran it, and found real gaps</h2>
<p>Two testers reproduced the check through a Crust bounty, each on their own machine. Both also tried to break it. Their runs covered the nine rules that existed then.</p>
<ul><li><b>TANGJIE-0212, macOS.</b> Two clean runs passed. Changing only a rule’s English still showed PASS. The report now says that no tool checks the English against the proof.</li>
<li><b>mrbuho-O, Windows 11.</b> The check crashed, and all seven replays failed because of line endings. They sent the fix. They also emptied one theorem and still got PASS. Every theorem is now compared with a written statement.</li></ul>
<div class="links"><a href="{REPORTS}/TANGJIE-0212.md">macOS report</a><a href="{REPORTS}/mrbuho-O.md">Windows report</a></div></section>

<section><h2>Crust and Lean run the same rule: the math ties, Crust’s program is lighter</h2>
<p>We wrote Percolator’s collateral withdrawal math as two small programs with the same account checks. Each block below is one instruction of a successful withdrawal, and costs one compute unit (CU). The tall blocks are the math: {CRUST['math'].count('1')} on each side. Crust saves on the account checks, loading and saving around it.</p>
{strip(CRUST, 'Crust')}{strip(LEAN, 'Lean')}
<h3>4,000 cases, no wrong answers</h3>
<div class="two"><div>{field()}</div><div><p>Each dot is one case. The left half is Crust, the right half is Lean. Every answer matched Percolator’s own Lean formula, including the reason for each refusal.</p>
<p><span class="half"></span> Bright: the withdrawal went through, {R['accepted']:,} cases.</p><p><span class="half dim"></span> Dim: correctly refused, {R['cases'] - R['accepted']:,} cases.</p>
<p>From top to bottom: 1,500 cases near a limit, 1,500 with extreme numbers, and 1,000 valid ones across the full range.</p>
<table><tr><th>Program size</th><th></th></tr><tr><td>Crust</td><td>{CRUST['bytes']:,} bytes</td></tr><tr><td>Lean</td><td>{LEAN['bytes']:,} bytes</td></tr></table></div></div>
<h3>Then we broke the Crust version four times</h3>
<p>White dots are wrong answers. The cases caught every bug. Crust’s own proof rejected only one: the other three refuse some valid withdrawals, and we had not written a rule saying when a withdrawal must go through. A proof is only as good as its rules.</p>
<div class="four">{broken()}</div>
<p class="note">These programs only update a record. They don’t move tokens or check that prices are fresh, so this is not the cost of Percolator’s real withdrawal. Crust uses its <code>--optimize</code> option; without it the same call takes {R['crust_cu_without_optimize']} CU. Crust’s proof relies on the Z3 solver, while Lean’s are checked by its kernel, which is a stronger guarantee.</p>
<div class="links"><a href="{REPO}/tree/crust/crust/benchmarks/withdrawal">Run the benchmark yourself</a></div></section>

<section><h2>Replayed against Percolator’s compiled programs</h2>
<p>A separate Crust model predicted each result, then the compiled reference programs ran in a local Solana VM: 5,037 instruction runs. We also changed 11 rules on purpose, and the replay caught all 11. Some recorded payouts, in the token’s smallest unit:</p>
<table><tr><th>Scenario</th><th>Recorded payout</th></tr>{paid}</table>
<p>These are synthetic examples, not a quote or a withdrawal service.</p>
<div class="links"><a href="{REPO}/blob/5ae9c67bde36d4a1f3bb06a83fc2b1a90a51a90b/crust/lifecycle-replay-receipt.json">Pinned replay receipt</a><a href="{REPO}/actions/runs/51258115823">CI run</a><a href="{REPO}/actions/runs/51136815686">First run, built from source</a><a href="{REPO}/tree/crust/crust">Research repository</a><a href="https://github.com/aeyakovenko/percolator-antt/pull/9">Upstream draft PR #9</a></div></section>

<section><h2>Run it yourself</h2><p>Requires git and Python 3.10+. The first run downloads the pinned Crust compiler. No wallet or funds are needed.</p><pre>git clone -b demo {REPO}
cd percolator-crust
python3 crust/demo.py</pre><p>The Crust language, compiler and prover are open source under Apache License 2.0.</p></section>

<section><h2>What is still open</h2><ul>
<li>Vaults with open positions, Token-2022, vault creation and vault deposits are not covered.</li>
<li>Nothing here proves Percolator’s compiled programs. They were only run and compared.</li>
<li>In two cases, Crust and the compiled programs refuse with different error codes.</li>
<li>How a vault values its positions is an input here, not something we model.</li>
<li>There has been no audit or security review, and nothing was deployed.</li></ul></section>
<footer>Research page by <a href="https://github.com/Solizardking">@solizardking</a>. Independent Crust research. Not an official Percolator product, and not endorsed by its authors. This page has no wallet, transactions or trading. <a href="https://crust.trade">crust.trade</a></footer></main></body></html>
"""


if __name__ == "__main__":
    text = page()
    if "--check" in sys.argv[1:]:
        if OUT.read_text(encoding="utf-8") != text:
            raise SystemExit("site/index.html is out of date: run python3 site/build.py")
        print("site/index.html is current")
    else:
        OUT.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote site/index.html, {len(text.encode()):,} bytes")
