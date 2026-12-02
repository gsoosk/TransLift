#!/usr/bin/env python3
"""List the conflicting operation pairs of each app's reviewed transactions, for the commutativity phase.

Usage: commute_pairs.py [apps ...] [--kinds explicit[,implicit,adhoc]]

  Reads output/<app>/out_reviewed.json and checks that output/<app>/tx-blocks/ (export_blocks.py --reviewed), the
  analyst's input, is complete and not older than it; then writes
  output/<app>/commute/candidates.json: every pair of database operations, operation by operation and including two
  instances of the same transaction, that share a table at least one of them writes. Only transactions of the given
  kinds (default explicit) with a review verdict (confirmed, corrected, added) take part. Pairs of the same two
  statement sites form a group; groups are filed by table. Agents judge them in reviews/<app>/commute/
  (docs/commutativity-rules.md); check with commute_check.py, report with commute_report.py."""
import argparse, glob, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import commutelib
import kitlib


def block_paths(app, data):
    """Transaction key -> its final Markdown file (output/<app>/tx-blocks/<kind>/<number>_<root>.md), if present."""
    out = {}
    for t in data['transactions']:
        num = kitlib.tx_num(t)
        num = f"{int(num):05d}" if num.isdigit() else num
        hits = sorted(glob.glob(os.path.join(kitlib.blocks_dir(app), t['kind'], glob.escape(num) + '_*.md')))
        out[t['key']] = os.path.relpath(hits[0], kitlib.ROOT) if hits else None
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('apps', nargs='*', help='app slugs (default: every app with output/<app>/out_reviewed.json)')
    ap.add_argument('--kinds', default='explicit', help='comma-separated transaction kinds (default explicit)')
    a = ap.parse_args()
    kinds = tuple(k.strip() for k in a.kinds.split(',') if k.strip())
    bad = [k for k in kinds if k not in kitlib.KINDS]
    if bad or not kinds:
        raise SystemExit(f"--kinds takes {', '.join(kitlib.KINDS)}")
    apps, failed = kitlib.app_list(a.apps), False
    for app in apps:
        if not os.path.exists(kitlib.out_rev_json(app)):
            if a.apps:
                print(f"{app}: no output/{app}/out_reviewed.json: run python3 tools/apply_reviews.py {app}")
            continue
        sha = commutelib.source_sha(app)
        data = kitlib.load_out(app, reviewed=True)
        blocks = block_paths(app, data)
        c = commutelib.build_candidates(app, data, kinds, blocks)
        c['source_sha256'] = sha
        cov, n = c['coverage'], c['counts']
        if not cov['reviewed']:
            print(f"{app}: no reviewed {'/'.join(kinds)} transactions: nothing to pair")
            if os.path.exists(commutelib.candidates_path(app)):
                os.remove(commutelib.candidates_path(app))
                print(f"  removed the old output/{app}/commute/candidates.json")
            continue
        index = os.path.join(kitlib.blocks_dir(app), 'index.md')
        problem = commutelib.blocks_problem(c, os.path.getmtime(index) if os.path.exists(index) else None,
                                            os.path.getmtime(kitlib.out_rev_json(app)))
        if problem:
            print(problem + '\n  the analyst reads these files, so no candidates were written')
            failed = True
            continue
        kitlib.jdump(c, commutelib.candidates_path(app))
        print(f"{app}: {n['pairs']:,} pairs in {n['groups']:,} groups over {len(c['tables'])} tables · "
              f"{cov['reviewed']}/{cov['in_scope']} {'/'.join(kinds)} transactions reviewed · "
              f"{n['ops']} operations ({n['ops_without_table']} without a table)")
        for table, gs in sorted(c['tables'].items(), key=lambda kv: -sum(len(g['pairs']) for g in kv[1])):
            shared = sum(1 for g in gs if g['shared_site'])
            print(f"  {table:40s} {len(gs):5d} groups {sum(len(g['pairs']) for g in gs):7,d} pairs"
                  + (f"  ({shared} shared-site)" if shared else ''))
        if cov['reviewed'] < cov['in_scope']:
            print(f"  warning: {cov['in_scope'] - cov['reviewed']} {'/'.join(kinds)} transactions are not reviewed "
                  f"and are left out until they are")
        print(f"  wrote {os.path.relpath(commutelib.candidates_path(app), kitlib.ROOT)}")
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
