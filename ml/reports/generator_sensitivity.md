# Route B sensitivity (P1.14)

Every cell of the grid pre-registered in `ml/src/generator_config.yaml` → `sensitivity`. Each cell changes one setting from the headline run. The headline is the pre-registered run, not the best cell. "not run" means that model was not trained for the cell: on this machine (RAM cap 2.5 GB per job, shared by several agents) one route-B Random Forest peaks at ~2.8 GB and one XGBoost run takes ~1 h at ~2.9 GB, so only the Decision Tree was run for the variant cells. The corpus size and ceiling are reported for every cell.

How each cell was produced (corpus deleted afterwards; it is regenerable from the seed):
`generate_corpus.py --out-dir ml/data/processed/<cell> [--seed S | --noise P | --structure <cell>/structure.npz]` (cut-point cells: `build_generator_structure.py --cut-points a b c --out-npz <cell>/structure.npz`) → `prepare_data.py --corpus generated --corpus-dir <cell>` → `train_classifiers.py --corpus generated --corpus-dir <cell> --models dt` → `eval_classifier.py --corpus generated --corpus-dir <cell>`; then `eval_classifier.py --sensitivity`.

| Cell | Change | Rows after de-dup | Ceiling | DT acc | RF acc | XGB acc | XGB macro F1 | XGB top-5 |
|---|---|---|---|---|---|---|---|---|
| headline (pre-registered) | seed 42, noise 0.005, cut-points [0.6, 0.25, 0.05] | 235390 | 98.90 % | 61.39 % | 77.11 % | 30.71 % | 29.57 % | 64.40 % |
| seed 1 | seed 1 | 235158 | 98.90 % | 61.32 % | not run | not run | not run | not run |
| seed 2 | seed 2 | 235314 | 98.87 % | 61.46 % | not run | not run | not run | not run |
| seed 3 | seed 3 | 235348 | 98.90 % | 61.11 % | not run | not run | not run | not run |
| seed 4 | seed 4 | 235240 | 98.89 % | 61.75 % | not run | not run | not run | not run |
| seed 5 | seed 5 | 235270 | 98.89 % | 61.29 % | not run | not run | not run | not run |
| noise 0.0025 | flip probability 0.0025 | 206075 | 96.75 % | 64.76 % | not run | not run | not run | not run |
| noise 0.01 | flip probability 0.01 | 245476 | 99.90 % | 53.81 % | not run | not run | not run | not run |
| cut-points lower | cut-points [0.55, 0.2, 0.025] | 234880 | 99.07 % | 63.71 % | not run | not run | not run | not run |
| cut-points higher | cut-points [0.65, 0.3, 0.075] | 235687 | 98.72 % | 60.01 % | not run | not run | not run | not run |
