#!/usr/bin/env python3
"""Commutativity results per app and for the corpus.

Usage: commute_report.py [--out output/_corpus/deliver]

  Takes every app with output/<app>/commute/candidates.json whose candidates are current and whose analyst
  judgments pass commute_check.py, writes output/<app>/commute.json ({app, summary, pairs}) for each, and over all of
  them (never a subset, so the corpus files always cover every finished app):
    commute_pairs.csv     one row per conflicting operation pair with the verdict that applies to it, its evidence
                          and its statement pair (group_id)
    commute_summary.csv   per app and TOTAL: VIC3's Table 1 (conflicting_pairs = Cp, pairs_column_conflict = Cv,
                          pairs_commuting = Cc, commute_rate_pct = Cc/Cv), counts per reason, the same over
                          statement pairs, and how often the reviewer agent changed a judgment
    commute_columns.csv   what every column of the two CSVs means (file, column, meaning)
    commute_stats.json    the summaries as JSON, with the column meanings
  Unclear pairs count as not commuting. stage is 'reviewed' when commute_check.py --reviewed passes (reviews are
  counted only then), else 'analysed'. Outputs of apps that are no longer complete are removed."""
import argparse, csv, glob, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import commutelib
import kitlib

CORPUS_FILES = ('commute_pairs.csv', 'commute_summary.csv', 'commute_columns.csv', 'commute_stats.json')


def write_csv(path, fields, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='', encoding='utf8') as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def drop(path):
    if os.path.exists(path):
        os.remove(path)
        print(f"  removed {os.path.relpath(path, kitlib.ROOT)}")


def app_result(app, meta):
    """(summary, rows) of one finished app, or None after saying why it is skipped."""
    cands = commutelib.load_candidates(app)
    stale = commutelib.outdated(app, cands)
    if stale:
        print(f"{app}: skipped: {stale.split(': ', 1)[1]}")
        return None
    groups, perr = commutelib.load_judgments(app)
    res = commutelib.check(cands, groups)
    if perr or not res['ok']:
        print(f"{app}: skipped, analysis incomplete ({res['done']}/{res['total']} groups done; "
              f"see python3 tools/commute_check.py {app})")
        return None
    stage = 'reviewed' if commutelib.check(cands, groups, reviewed=True)['ok'] else 'analysed'
    rows = commutelib.resolve(cands, groups, with_reviews=stage == 'reviewed')
    return commutelib.summarize(app, cands, rows, stage, (meta.get(app) or {}).get('name', '')), rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', default=kitlib.DELIVER)
    a = ap.parse_args()
    meta = kitlib.repo_meta()
    summaries, pairs = [], []
    for app in kitlib.app_list():
        if not os.path.exists(commutelib.candidates_path(app)):
            continue
        out = kitlib.app_out(app, 'commute.json')
        r = app_result(app, meta)
        if r is None:
            drop(out)
            continue
        s, rows = r
        kitlib.jdump({'app': app, 'generated_at': kitlib.now(), 'summary': s, 'pairs': rows}, out)
        summaries.append(s)
        pairs += rows
    for p in glob.glob(kitlib.P('output', '*', 'commute.json')):
        if os.path.basename(os.path.dirname(p)) not in {s['app'] for s in summaries}:
            drop(p)
    if not summaries:
        print('no app has a complete commutativity analysis yet')
        for f in CORPUS_FILES:
            drop(os.path.join(a.out, f))
        return
    total = commutelib.combine(summaries)
    write_csv(os.path.join(a.out, 'commute_pairs.csv'), commutelib.PAIR_FIELDS, pairs)
    write_csv(os.path.join(a.out, 'commute_summary.csv'), commutelib.SUMMARY_FIELDS, summaries + [total])
    write_csv(os.path.join(a.out, 'commute_columns.csv'), ['file', 'column', 'meaning'], commutelib.column_notes())
    kitlib.jdump({'generated_at': kitlib.now(), 'apps': {s['app']: s for s in summaries}, 'total': total,
                  'columns': dict(commutelib.SUMMARY_COLUMNS)}, os.path.join(a.out, 'commute_stats.json'))
    fmt = '{:30s} {:9s} {:>11} {:>14} {:>9} {:>8} {:>8} {:>10} {:>9}'
    dash = lambda v: '-' if v is None else v
    print(fmt.format('app', 'stage', 'conflicting', 'column_conflict', 'commuting', 'rate%', 'unclear',
                     'statements', 'fixed%'))
    for s in summaries + [total]:
        print(fmt.format(s['app'][:30], s['stage'], s['conflicting_pairs'], s['pairs_column_conflict'],
                         s['pairs_commuting'], dash(s['commute_rate_pct']), s['pairs_unclear'], s['statement_pairs'],
                         dash(s['reviewer_fix_rate_pct'])))
    print(f"wrote {os.path.relpath(a.out, kitlib.ROOT)}/commute_pairs.csv ({len(pairs):,} rows), commute_summary.csv, "
          f"commute_columns.csv (what each column means), commute_stats.json and output/<app>/commute.json")


if __name__ == '__main__':
    main()
