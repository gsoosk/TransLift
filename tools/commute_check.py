#!/usr/bin/env python3
"""The commutativity agents' helper for one app.

  commute_check.py <app>                     check the analyst's judgments: what is done, invalid, stale or left
  commute_check.py <app> --reviewed          the same, and every group must also carry the reviewer's 'review'
                                             made for its current pairs
  commute_check.py <app> --show <table>      the groups of one table: both statements, their SQL, every pair with
                                             its transactions and their files under output/<app>/tx-blocks/
  commute_check.py <app> --skeleton <table>  JSON to fill in for the table's groups that are missing or changed

Candidates: output/<app>/commute/candidates.json (commute_pairs.py). Judgments: reviews/<app>/commute/*.json.
The last line is "PASS · <done>/<total> groups done" or "FAIL · ..."; exit status 0 on PASS, 1 otherwise.
The format is in docs/commutativity-rules.md."""
import argparse, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import commutelib
import kitlib

MAX_LINES = 40


def site_line(s):
    rw = ' · '.join(x for x in (f"reads {','.join(s['reads'])}" if s['reads'] else '',
                                f"writes {','.join(s['writes'])}" if s['writes'] else '') if x)
    return f"{s['op']} {s['api'] or ''} `{s['call']}` at {s['at']} · {rw}"


def marks(side):
    m = [x for x in ('loop', 'cond') if side.get(x)] + list(side.get('flags') or [])
    return f" [{', '.join(m)}]" if m else ''


def group_state(j, g, invalid, reviewed):
    if j is None:
        return 'missing'
    where = f" in {j.get('_file')}"
    if j.get('pairs_hash') != g['pairs_hash']:
        return 'changed: judge it again and copy the new pairs_hash' + where
    if g['group_id'] in invalid:
        return 'invalid' + where
    rv = j.get('review')
    if isinstance(rv, dict) and commutelib.review_current(j):
        return f"judged, review {rv.get('status')}" + where
    return ('judged, not reviewed' if reviewed or rv is None else 'judged, review outdated') + where


def show(app, cands, groups, table):
    gs = cands['tables'].get(table)
    if gs is None:
        raise SystemExit(f"{app}: no candidate table {table!r}; tables: {', '.join(cands['tables'])}")
    judged = {}
    for j in groups:
        if isinstance(j.get('group_id'), str):
            judged.setdefault(j['group_id'], j)
    invalid = set(commutelib.check(cands, groups)['invalid'])
    txs, used = cands['transactions'], []
    print(f"{app} · table {table} · {len(gs)} groups · {sum(len(g['pairs']) for g in gs)} pairs")
    print(f"judgments go to reviews/{app}/commute/{table}.json (large tables also {table}.2.json, ...)\n")
    for g in gs:
        print(f"group {g['group_id']}  pairs_hash {g['pairs_hash']}  {len(g['pairs'])} pairs"
              + ('  shared_site' if g['shared_site'] else '')
              + f"  [{group_state(judged.get(g['group_id']), g, invalid, False)}]")
        if len(g['shared_tables']) > 1:
            print(f"  shares {', '.join(g['shared_tables'])}")
        for side in ('a', 'b'):
            print(f"  {side.upper()}: {site_line(g[side])}")
            if g[side]['sql']:
                print(f"     sql: {g[side]['sql']}")
        for p in g['pairs']:
            ka, kb = p['a']['key'], p['b']['key']
            used += [ka, kb]
            print(f"    {p['pair_id']}  A = {txs[ka]['root']} #{p['a']['n']}{marks(p['a'])}  ~  "
                  f"B = {txs[kb]['root']} #{p['b']['n']}{marks(p['b'])}"
                  + ('  (two instances of one transaction)' if ka == kb else ''))
        print()
    print('transactions (#n is row n of "Database operations" in these files; [loop], [cond] are per pair):')
    for k in dict.fromkeys(used):
        print(f"  {k}  {txs[k]['root']}  {txs[k]['block'] or txs[k]['file'] + ':' + str(txs[k]['line'])}")


def skeleton(app, cands, groups, table):
    if table not in cands['tables']:
        raise SystemExit(f"{app}: no candidate table {table!r}; tables: {', '.join(cands['tables'])}")
    judged = {j['group_id']: j for j in groups if isinstance(j.get('group_id'), str)}
    out = []
    for g in cands['tables'][table]:
        j = judged.get(g['group_id'])
        if j is not None and j.get('pairs_hash') == g['pairs_hash']:
            continue
        s = {'group_id': g['group_id'], 'pairs_hash': g['pairs_hash'], 'verdict': '', 'confidence': '',
             'evidence': [], 'note': ''}
        if g['shared_site']:
            s['callers'] = ''
        out.append(s)
    print(json.dumps({'table': table, 'groups': out}, indent=1))


def report(app, cands, res, reviewed):
    print(f"{app} · {'review' if reviewed else 'analyst'} check · {res['done']}/{res['total']} groups done · "
          f"{cands['counts']['pairs']:,} pairs over {len(cands['tables'])} tables")
    order = list(cands['tables'])
    left = {}
    for key, what in (('missing', 'not judged'), ('changed', 'changed since judged'), ('unreviewed', 'not reviewed')):
        for t, gids in res[key].items():
            left.setdefault(t, []).append(f"{len(gids)} groups {what}")
    for t in sorted(left, key=order.index):
        print(f"  {t:40s} {', '.join(left[t])}")
    for title, items in (('problems', res['errors']), ('stale', res['stale'])):
        if items:
            print(f"{title} ({len(items)}):")
            for e in items[:MAX_LINES]:
                print(f"  {e}")
            if len(items) > MAX_LINES:
                print(f"  ... {len(items) - MAX_LINES} more")
    if left:
        print(f"next: python3 tools/commute_check.py {app} --show {min(left, key=order.index)}")
    print(f"{'PASS' if res['ok'] else 'FAIL'} · {res['done']}/{res['total']} groups done")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('app')
    ap.add_argument('--reviewed', action='store_true', help="also require the reviewer's review on every group")
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--show', metavar='TABLE')
    g.add_argument('--skeleton', metavar='TABLE')
    a = ap.parse_args()
    app = kitlib.app_list([a.app])[0]
    cands = commutelib.load_candidates(app)
    stale = commutelib.outdated(app, cands)
    if stale:
        print(stale)
        print('Stop and report this: the candidates must be listed again before judging continues.')
        print(f"FAIL · 0/{cands['counts']['groups']} groups done")
        sys.exit(1)
    groups, perr = commutelib.load_judgments(app)
    if a.show:
        return show(app, cands, groups, a.show)
    if a.skeleton:
        return skeleton(app, cands, groups, a.skeleton)
    res = commutelib.check(cands, groups, a.reviewed)
    if perr:
        res['errors'] = perr + res['errors']
        res['ok'] = False
    report(app, cands, res, a.reviewed)
    sys.exit(0 if res['ok'] else 1)


if __name__ == '__main__':
    main()
