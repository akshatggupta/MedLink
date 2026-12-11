"""P1.12 — count duplicates, conflicting vectors, the accuracy ceiling and class sizes.

Copied from ``plan/evidence/profile_dataset.py`` (the planning-time count). The counting is
unchanged; additions: a ``--parquet`` input (generated corpus), ``--out`` file, and the exact
(unrounded) ceilings with their numerators / denominators next to the rounded ones.

Usage:
  python ml/eval/profile_dataset.py < ml/data/raw/diseases_symptoms.csv          # as the original
  python ml/eval/profile_dataset.py --csv ml/data/raw/diseases_symptoms.csv --out ml/reports/public_profile.json
  python ml/eval/profile_dataset.py --parquet ml/data/processed/generated/corpus.parquet --out ml/reports/generated_profile.json
"""

import argparse
import csv
import io
import json
import sys
from collections import Counter, defaultdict


def rows_from_csv(stream):
    r = csv.reader(stream)
    header = next(r)
    return header, r


def rows_from_parquet(path):
    import pandas as pd

    df = pd.read_parquet(path)
    cols = ["disease"] + [c for c in df.columns if c not in ("disease", "label")]
    df = df[cols]
    header = list(cols)
    header[0] = "diseases"

    def gen():
        names = df["disease"].astype(str).to_numpy()
        X = df[cols[1:]].to_numpy()
        for name, x in zip(names, X):
            yield [name] + [str(int(v)) for v in x]

    return header, gen()


def profile(header, r):
    nfeat = len(header) - 1
    pair = Counter(); n = 0; colsum = [0]*nfeat; ones_hist = Counter(); bad = 0
    colsum_all = [0]*nfeat
    for row in r:
        if len(row) != nfeat + 1: bad += 1; continue
        n += 1
        bits = ''.join('1' if v.strip() in ('1','1.0') else '0' for v in row[1:])
        x = int(bits, 2)
        pair[(x, row[0])] += 1
        c = bits.count('1'); ones_hist[c] += 1
        if n % 5 == 0:
            for i, ch in enumerate(bits):
                if ch == '1': colsum[i] += 1
        for i, ch in enumerate(bits):
            if ch == '1': colsum_all[i] += 1
    by_x = defaultdict(dict)
    for (x, y), c in pair.items(): by_x[x][y] = c
    diseases = Counter(); dd = Counter()
    for (x, y), c in pair.items(): diseases[y] += c; dd[y] += 1
    ceil_raw_num = sum(max(d.values()) for d in by_x.values())
    ceil_raw = ceil_raw_num / n
    npairs = len(pair)
    ceil_dedup = len(by_x) / npairs
    conflict_x = sum(1 for d in by_x.values() if len(d) > 1)
    rows_conflict_dedup = sum(len(d) for d in by_x.values() if len(d) > 1)
    sizes = sorted(dd.values())
    return dict(
      rows=n, malformed=bad, header_fields=len(header), features=nfeat,
      unique_header_names=len(set(h.strip().lower() for h in header[1:])),
      diseases=len(diseases),
      unique_xy_pairs=npairs, exact_duplicate_rows=n - npairs, dup_share=round((n-npairs)/n,4),
      unique_x=len(by_x), x_with_conflicting_labels=conflict_x,
      dedup_rows_in_conflict=rows_conflict_dedup,
      accuracy_ceiling_raw=round(ceil_raw,4), accuracy_ceiling_after_dedup=round(ceil_dedup,4),
      accuracy_ceiling_raw_exact=dict(value=ceil_raw, numerator=ceil_raw_num, denominator=n),
      accuracy_ceiling_after_dedup_exact=dict(value=ceil_dedup, numerator=len(by_x), denominator=npairs),
      class_sizes_after_dedup=dict(min=sizes[0], median=sizes[len(sizes)//2], max=sizes[-1],
         lt2=sum(s<2 for s in sizes), lt5=sum(s<5 for s in sizes), lt10=sum(s<10 for s in sizes), lt50=sum(s<50 for s in sizes)),
      class_sizes_raw=dict(min=min(diseases.values()), max=max(diseases.values()), lt2=sum(v<2 for v in diseases.values()), lt5=sum(v<5 for v in diseases.values())),
      symptoms_per_row=dict(min=min(ones_hist), max=max(ones_hist), mean=round(sum(k*v for k,v in ones_hist.items())/n,2), zero_rows=ones_hist.get(0,0), one_symptom_rows=ones_hist.get(1,0)),
      never_active_features_in_20pct_sample=sum(1 for c in colsum if c==0),
      never_active_features_all_rows=sum(1 for c in colsum_all if c==0),
      header_sample=header[:4], header_with_comma=[h for h in header if ',' in h][:10],
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", default=None)
    ap.add_argument("--parquet", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    if args.parquet:
        header, r = rows_from_parquet(args.parquet)
        src = args.parquet
    elif args.csv:
        f = open(args.csv, encoding="utf-8", newline="")
        header, r = rows_from_csv(f)
        src = args.csv
    else:
        header, r = rows_from_csv(io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", newline=""))
        src = "stdin"
    out = profile(header, r)
    out = {"source": src, **out}
    txt = json.dumps(out, indent=1)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(txt + "\n")
    print(txt)


if __name__ == "__main__":
    main()
